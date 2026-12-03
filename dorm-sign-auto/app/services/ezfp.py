# -*- coding: utf-8 -*-
"""
services/ezfp.py — 易支付（www.ezfp.cn）V2 接口客户端

文档：https://www.ezfp.cn/doc/index.html
协议：application/x-www-form-urlencoded → JSON，UTF-8，SHA256WithRSA

签名（请求）：取所有非空参数，剔除 sign / sign_type，
             按键名 ASCII 升序拼成 k=v&k=v，用【商户私钥】RSA-SHA256 签名后 base64。
验签（返回/回调）：用【平台公钥】对同一待签名串校验 sign。

注意：本模块只负责协议，不落库；订单状态由 api/v1/pay.py 维护。
"""
from __future__ import annotations

import base64
import ipaddress
import logging
import time
from functools import lru_cache
from typing import Any, Mapping

import requests
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from app.core.config import settings

logger = logging.getLogger("app.ezfp")

_SKIP_FIELDS = {"sign", "sign_type"}


class EzfpError(RuntimeError):
    """易支付调用失败（网络/签名/业务错误统一抛出）。"""


# ---------- 密钥 ----------

def _to_pem(raw: str, kind: str) -> bytes:
    """商户后台复制出来的是纯 base64（不带 PEM 头），这里统一补成 PEM。"""
    text = (raw or "").strip()
    if not text:
        raise EzfpError(f"未配置易支付密钥（{kind}）")
    if "-----BEGIN" in text:
        return text.encode("utf-8")
    body = "".join(text.split())
    lines = "\n".join(body[i:i + 64] for i in range(0, len(body), 64))
    label = "PRIVATE KEY" if kind == "private" else "PUBLIC KEY"
    return f"-----BEGIN {label}-----\n{lines}\n-----END {label}-----\n".encode("utf-8")


@lru_cache(maxsize=1)
def _private_key():
    return serialization.load_pem_private_key(
        _to_pem(settings.EZFP_PRIVATE_KEY, "private"), password=None
    )


@lru_cache(maxsize=1)
def _platform_public_key():
    return serialization.load_pem_public_key(
        _to_pem(settings.EZFP_PLATFORM_PUBLIC_KEY, "public")
    )


def reset_keys() -> None:
    """配置热更新/测试时清空密钥缓存。"""
    _private_key.cache_clear()
    _platform_public_key.cache_clear()


# ---------- 签名 ----------

def build_sign_string(params: Mapping[str, Any]) -> str:
    """待签名串：非空参数剔除 sign/sign_type 后按 key 的 ASCII 升序拼 k=v&k=v。"""
    pairs: list[tuple[str, str]] = []
    for key, value in params.items():
        if key in _SKIP_FIELDS or value is None:
            continue
        text = str(value)
        if text == "":
            continue
        pairs.append((str(key), text))
    pairs.sort(key=lambda kv: kv[0])
    return "&".join(f"{k}={v}" for k, v in pairs)


def sign(params: Mapping[str, Any]) -> str:
    data = build_sign_string(params).encode("utf-8")
    signature = _private_key().sign(data, padding.PKCS1v15(), hashes.SHA256())
    return base64.b64encode(signature).decode("ascii")


def verify(params: Mapping[str, Any]) -> bool:
    """校验返回数据/异步通知的 sign。缺字段或格式错误一律视为不通过。"""
    got = str(params.get("sign") or "").strip()
    if not got:
        return False
    data = build_sign_string(params).encode("utf-8")
    try:
        _platform_public_key().verify(
            base64.b64decode(got, validate=False),
            data,
            padding.PKCS1v15(),
            hashes.SHA256(),
        )
        return True
    except (InvalidSignature, ValueError, TypeError) as e:
        logger.warning("易支付验签失败：%s", e)
        return False


# ---------- HTTP ----------

def _post(path: str, payload: Mapping[str, Any], *, verify_response: bool = True) -> dict:
    if not settings.EZFP_PID:
        raise EzfpError("未配置 EZFP_PID")
    body: dict[str, Any] = {k: v for k, v in payload.items() if v is not None and v != ""}
    body["pid"] = settings.EZFP_PID
    body["timestamp"] = str(int(time.time()))
    body["sign_type"] = "RSA"
    body["sign"] = sign(body)

    url = settings.EZFP_GATEWAY.rstrip("/") + path
    try:
        resp = requests.post(url, data=body, timeout=settings.EZFP_TIMEOUT)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        logger.error("易支付请求失败 %s：%s", path, e)
        raise EzfpError(f"支付网关请求失败：{e}") from e
    except ValueError as e:
        logger.error("易支付返回非 JSON %s：%s", path, e)
        raise EzfpError("支付网关返回格式异常") from e

    if not isinstance(data, dict):
        raise EzfpError("支付网关返回格式异常")
    if verify_response and data.get("sign") and not verify(data):
        raise EzfpError("支付网关返回验签失败")
    return data


# ---------- 业务接口 ----------

def _public_ip(raw: str | None) -> str | None:
    """下单 IP 必须是公网地址。

    网关拿到 127.0.0.1 / 10.x / 192.168.x 这类地址会直接返回「系统异常无法完成付款」，
    所以这里把回环、内网、链路本地、保留地址一律剔除（不传比传错安全）。
    """
    text = (raw or "").strip()
    if not text:
        return None
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return text
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
        return None
    return text


def create_payment(
    *,
    out_trade_no: str,
    money: str,
    name: str,
    clientip: str | None = None,
    pay_type: str | None = None,
    method: str = "jump",
    device: str = "mobile",
    param: str | None = None,
) -> dict:
    """统一下单：返回 {trade_no, pay_type, pay_info}，method=jump 时 pay_info 为支付跳转 URL。"""
    data = _post("/api/pay/create", {
        "method": method,
        "device": device,
        "type": pay_type,
        "out_trade_no": out_trade_no,
        "notify_url": settings.EZFP_NOTIFY_URL,
        "return_url": settings.EZFP_RETURN_URL,
        "name": name,
        "money": money,
        "clientip": _public_ip(clientip) or (settings.EZFP_CLIENT_IP_FALLBACK or None),
        "param": param,
    })
    if int(data.get("code", -1)) != 0:
        raise EzfpError(data.get("msg") or "下单失败")
    if not data.get("pay_info"):
        raise EzfpError(data.get("msg") or "下单失败：未返回支付信息")
    return data


def close_payment(*, out_trade_no: str | None = None, trade_no: str | None = None) -> bool:
    """关闭未支付订单，避免平台上堆积废单。返回 True 表示已关闭或本来就不存在。"""
    if not out_trade_no and not trade_no:
        raise EzfpError("关闭订单需传 out_trade_no 或 trade_no")
    try:
        data = _post("/api/pay/close", {
            "out_trade_no": out_trade_no,
            "trade_no": trade_no,
        }, verify_response=False)
    except EzfpError as e:
        # 部分支付插件不支持关单，或订单已过期——都不影响主流程
        logger.info("关单未生效 %s：%s", out_trade_no or trade_no, e)
        return False
    return int(data.get("code", -1)) == 0


def query_payment(*, out_trade_no: str | None = None, trade_no: str | None = None) -> dict:
    """订单查询：status 0 未支付 / 1 已支付 / 2 已退款 / 3 已冻结 / 4 预授权。"""
    if not out_trade_no and not trade_no:
        raise EzfpError("查询订单需传 out_trade_no 或 trade_no")
    data = _post("/api/pay/query", {
        "out_trade_no": out_trade_no,
        "trade_no": trade_no,
    })
    if int(data.get("code", -1)) != 0:
        raise EzfpError(data.get("msg") or "订单查询失败")
    return data
