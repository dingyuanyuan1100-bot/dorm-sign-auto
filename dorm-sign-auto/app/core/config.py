# -*- coding: utf-8 -*-
"""
core/config.py — 应用配置（pydantic-settings，参考 market_system/app/core/confing.py）

配置优先级：环境变量 > .env > 默认值。
密钥兜底：.env 缺失时从 legacy/config.json 迁移（保证旧加密数据可解密），
          仍缺失则自动生成并回写 .env。
"""
import base64
import json
import logging
import os
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

logger = logging.getLogger("app.config")

# 项目根目录（app/core/config.py -> 项目根）
BASE_DIR = Path(__file__).resolve().parent.parent.parent


def _legacy_config() -> dict:
    """读取旧版 config.json（已归档在 legacy/ 下），用于密钥与任务 ID 迁移。"""
    path = BASE_DIR / "legacy" / "config.json"
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:  # 旧文件损坏不应阻断启动
        logger.warning("读取 legacy/config.json 失败：%s", e)
    return {}


def _generate_secret(length: int = 48) -> str:
    return base64.urlsafe_b64encode(os.urandom(length)).decode("ascii")


class Settings(BaseSettings):
    """应用配置。字段与旧 config.json 一一对应，命名统一为 SCREAMING_SNAKE。"""

    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # 应用
    APP_NAME: str = "dorm-sign-auto"
    TIMEZONE: str = "Asia/Shanghai"
    DEBUG: bool = False
    HOST: str = "0.0.0.0"
    PORT: int = 8805

    # 数据库（SQLite 异步）
    DATABASE_URL: str = f"sqlite+aiosqlite:///{BASE_DIR / 'data' / 'dorm_sign.db'}"

    # 安全
    SECRET_KEY: str = ""                 # JWT 签名密钥
    DORM_PASSWORD_ENCRYPT_KEY: str = ""  # 晚寝密码 AES-256-GCM 加密密钥
    ADMIN_TOKEN: str = ""                 # 意见反馈管理后台口令；为空时管理接口一律拒绝
    TOKEN_TTL_DAYS: int = 30
    MAX_LOGIN_PER_MINUTE: int = 30

    # 晚寝上游
    DORM_BASE_URL: str = "https://xskq.ahut.edu.cn"
    DORM_TASK_ID: str = ""
    DORM_ENABLE_API_LOG: bool = True

    # 调度器（默认关闭，延续"签到已停止使用"的决定）
    SCHEDULER_ENABLED: bool = False
    SCHEDULER_SCAN_INTERVAL_SECONDS: int = 20
    SCHEDULER_MAX_CONCURRENT: int = 5
    # 到点后的错峰窗口（秒）：任务按 id+日期 取固定偏移，避免整点集中打上游
    SCHEDULER_JITTER_SECONDS: int = 90

    # ---------- 签到付费墙 ----------
    # 作用面严格限制在「签到」：手动立即签到 + 自动调度。
    # 任务增删改、位置、日志、反馈、支付等一律不校验，保证未订阅也能正常用其他功能。
    PAYWALL_ENABLED: bool = True
    # 空 = 立即生效；有值则到点前全部放行（缓冲期），形如 2026-12-07T15:30:00（本地时区）
    PAYWALL_START_AT: str = ""

    # ---------- 强制更新 ----------
    # 空 = 不自动翻转。有值则到点后由后台任务把 version.json 的 force 改为 true。
    # 直接写 force:true 会立刻拦住所有老客户端，所以用时间开关控制。
    FORCE_UPDATE_AT: str = ""
    UPDATE_MANIFEST_PATH: str = "/www/wwwroot/dorm-app-web/update/version.json"

    # 支付（易支付 V2，文档：https://www.ezfp.cn/doc/index.html）
    # 商户私钥只读环境变量；绝不可写入代码仓库或打进客户端
    EZFP_ENABLED: bool = False
    EZFP_GATEWAY: str = "https://www.ezfp.cn"
    EZFP_PID: str = ""
    EZFP_PRIVATE_KEY: str = ""           # 商户私钥（PKCS#8，base64，可带 PEM 头）
    EZFP_PLATFORM_PUBLIC_KEY: str = ""   # 平台公钥，用于异步通知/接口返回验签
    EZFP_NOTIFY_URL: str = "https://www.wuxianshitu.icu/api/pay/notify"
    EZFP_RETURN_URL: str = "https://www.wuxianshitu.icu/api/pay/return"
    EZFP_TIMEOUT: int = 15               # 单次请求超时（秒）
    # 本机/内网调试时替代 clientip：网关要求公网地址，回环与内网会被拒。
    # 生产环境 nginx 会透传 X-Forwarded-For，这里通常用不到。
    EZFP_CLIENT_IP_FALLBACK: str = ""
    # 可选：JSON 覆盖套餐定义，形如 {"month":{"months":1,"price":"9.90"}}
    EZFP_PLANS: str = ""
    # 未支付订单复用窗口（秒）：窗口内重复下单直接复用原单，不向平台重复建单。
    # 平台侧未支付订单堆积会触发风控，后台订单列表也会变脏。
    EZFP_ORDER_REUSE_SECONDS: int = 600
    # 同套餐+同支付方式的最小建单间隔（秒）：失败重试/连点过快时直接拦下。
    EZFP_ORDER_MIN_GAP_SECONDS: int = 15
    # 主动查单节流（秒）：客户端轮询每 2.5s 一次，不能每次都打到平台，否则等同刷接口。
    EZFP_QUERY_MIN_GAP_SECONDS: int = 15
    # 下单形态：jump=跳转收银台（含扫码）/ web=网页支付 / app=唤起 App（需平台开通对应通道）
    # 固定 jump：手机浏览器下返回 H5 收银台，配合 type 可直接走微信 H5 / 支付宝 WAP 支付；
    # app 需要客户端接原生 SDK，web 有概率退化成二维码，都不如 jump 稳。
    EZFP_METHOD: str = "jump"

    # 客户端深链：支付完成后从浏览器一键回到 App（AndroidManifest 里声明的 scheme）
    APP_SCHEME: str = "dormsign"
    ANDROID_PACKAGE: str = "top.domye.dorm"

    # 传输层信封加密（AES-GCM + RSA-OAEP）
    # 关闭时中间件完全不介入，所有请求按明文处理（老版本兼容）；
    # 开启后带 _enc 信封的请求会被解密，明文请求仍照常放行。
    TRANSFER_ENCRYPT_ENABLED: bool = False
    TRANSFER_KEY_PATH: str = str(BASE_DIR / "keys" / "transfer_private.pem")

    # CORS 白名单（逗号分隔；留空 = 仅同源）
    CORS_ORIGINS: str = ""


@lru_cache
def get_settings() -> Settings:
    """单例配置（lru_cache 保证只加载一次，参考 market_system 写法）。"""
    settings = Settings()
    legacy = _legacy_config()
    legacy_sec = legacy.get("security", {}) or {}
    legacy_dorm = legacy.get("dorm", {}) or {}

    changed = False
    if not settings.SECRET_KEY:
        settings.SECRET_KEY = legacy_sec.get("secret_key") or _generate_secret()
        changed = True
    if not settings.DORM_PASSWORD_ENCRYPT_KEY:
        settings.DORM_PASSWORD_ENCRYPT_KEY = (
            legacy_sec.get("dorm_password_encrypt_key") or _generate_secret()
        )
        changed = True
    if not settings.DORM_TASK_ID and legacy_dorm.get("task_id"):
        settings.DORM_TASK_ID = legacy_dorm["task_id"]
        changed = True

    if changed:
        _persist_env(settings)
        logger.info("已从 legacy/config.json 迁移或生成缺失的密钥/配置，回写到 .env")
    return settings


def _persist_env(settings: Settings) -> None:
    """把已补齐的关键配置写回 .env（追加/覆盖，保留其余键）。"""
    env_path = BASE_DIR / ".env"
    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8").splitlines()
    keys = {
        "SECRET_KEY": settings.SECRET_KEY,
        "DORM_PASSWORD_ENCRYPT_KEY": settings.DORM_PASSWORD_ENCRYPT_KEY,
        "DORM_TASK_ID": settings.DORM_TASK_ID,
    }
    existing = {line.split("=", 1)[0] for line in lines if "=" in line and not line.strip().startswith("#")}
    for k, v in keys.items():
        if k not in existing:
            lines.append(f"{k}={v}")
    env_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


settings = get_settings()
