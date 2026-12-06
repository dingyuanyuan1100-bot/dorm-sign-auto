package top.domye.dorm;

import android.app.AlertDialog;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageInfo;
import android.content.pm.PackageManager;
import android.content.pm.Signature;
import android.content.pm.SigningInfo;
import android.graphics.drawable.ColorDrawable;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.webkit.WebView;

import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;

import com.getcapacitor.BridgeActivity;

import java.security.MessageDigest;

/**
 * 全屏沉浸：设计稿自带状态栏与 Home 指示条，系统栏隐藏后画面与设计稿一致，
 * 从边缘上滑可临时唤出系统栏。
 *
 * 安全：
 *   1) 重打包检测 —— 启动时比对自身签名证书指纹，与官方不一致则拒绝运行。
 *      这是提高门槛，不是绝对防御（攻击者可以直接删掉这段代码），
 *      真正的兜底是证书绑定 + 服务端鉴权。
 *   2) release 版关闭 WebView 远程调试 —— 否则可用 Chrome attach 后改 JS，
 *      绕过包括信封加密公钥在内的一切前端校验。
 */
public class MainActivity extends BridgeActivity {
    /* 与 index.html 的 #boot-splash、启动主题 splash_background 完全同色 */
    private static final int BRAND = 0xFFBEF22F;

    private static final String TAG = "DormSign";

    /* 官方发布证书 SHA-256（与 apksigner 输出的 Signer #1 digest 一致） */
    private static final String OFFICIAL_CERT_SHA256 =
            "5e0a41184917b05c3f27c199f5434b6cdcfbb2a3e7517c39988ed4002809cecc";

    @Override
    public void onCreate(Bundle savedInstanceState) {
        // 启动到 WebView 画出第一帧之间有两处默认底色会导致闪白：
        //   1) 窗口背景 —— BridgeActivity 内部 setTheme 换掉启动主题后回到 AppCompat 默认浅色
        //   2) WebView 自身底色 —— 未配置 android.backgroundColor 时是白色
        // 这里在 super 之前就把窗口底色刷成品牌色，super 之后再补一次 WebView 底色，
        // 两层都盖住，启动页 → WebView 的交接就是同色过渡。
        getWindow().setBackgroundDrawable(new ColorDrawable(BRAND));

        // release 包必须关掉 WebView 调试：开启时任何能连 USB 的人都能改前端逻辑
        WebView.setWebContentsDebuggingEnabled(isDebuggable());

        // 应用内更新的安装步骤（必须在 super.onCreate 之前注册）
        registerPlugin(ApkInstallPlugin.class);

        super.onCreate(savedInstanceState);

        // 重打包检测：签名不符直接拒绝运行（debug 构建跳过，避免开发期误伤）
        if (!isDebuggable() && !isOfficialSignature()) {
            showTamperDialog();
            return;
        }

        WebView web = bridge != null ? bridge.getWebView() : null;
        if (web != null) {
            web.setBackgroundColor(BRAND);
            web.getRootView().setBackgroundColor(BRAND);
        }

        WindowCompat.setDecorFitsSystemWindows(getWindow(), false);
        applyImmersive();
    }

    /** 切回前台时重新进入沉浸，避免系统栏被永久唤出 */
    @Override
    public void onWindowFocusChanged(boolean hasFocus) {
        super.onWindowFocusChanged(hasFocus);
        if (hasFocus) applyImmersive();
    }

    private void applyImmersive() {
        WindowInsetsControllerCompat controller =
                WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView());
        if (controller != null) {
            controller.hide(WindowInsetsCompat.Type.systemBars());
            controller.setSystemBarsBehavior(
                    WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
        }
    }

    // ---------------- 完整性校验 ----------------

    private boolean isDebuggable() {
        return (getApplicationInfo().flags & ApplicationInfo.FLAG_DEBUGGABLE) != 0;
    }

    /**
     * 自身签名是否等于官方证书。
     * API 28+ 用 SigningInfo（能正确处理密钥轮换），更早版本退回 GET_SIGNATURES。
     */
    @SuppressWarnings("deprecation")
    private boolean isOfficialSignature() {
        try {
            PackageManager pm = getPackageManager();
            String pkg = getPackageName();
            Signature[] sigs;

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                PackageInfo info = pm.getPackageInfo(pkg, PackageManager.GET_SIGNING_CERTIFICATES);
                SigningInfo si = info.signingInfo;
                if (si == null) {
                    Log.w(TAG, "signingInfo 为空，无法校验");
                    return false;
                }
                // 优先取当前 APK 的签名者；该值为空时才退回签名历史（密钥轮换场景）
                sigs = si.getApkContentsSigners();
                if (sigs == null || sigs.length == 0) {
                    sigs = si.getSigningCertificateHistory();
                }
            } else {
                PackageInfo info = pm.getPackageInfo(pkg, PackageManager.GET_SIGNATURES);
                sigs = info.signatures;
            }

            if (sigs == null || sigs.length == 0) {
                Log.w(TAG, "取不到签名数组");
                return false;
            }
            for (Signature s : sigs) {
                if (OFFICIAL_CERT_SHA256.equalsIgnoreCase(sha256Hex(s.toByteArray()))) {
                    return true;
                }
            }
            Log.w(TAG, "签名指纹不匹配");
        } catch (Exception e) {
            Log.w(TAG, "签名校验异常", e);
        }
        return false;
    }

    private static String sha256Hex(byte[] data) {
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            byte[] h = md.digest(data);
            StringBuilder sb = new StringBuilder(h.length * 2);
            for (byte b : h) {
                // 必须 & 0xff：byte 直接格式化会符号扩展成 ffffff..
                sb.append(String.format("%02x", b & 0xff));
            }
            return sb.toString();
        } catch (Exception e) {
            return "";
        }
    }

    private void showTamperDialog() {
        try {
            new AlertDialog.Builder(this)
                    .setTitle("应用完整性校验未通过")
                    .setMessage("当前安装包的签名与官方发布版本不一致，可能已被重新打包。\n\n"
                            + "请卸载后从官方渠道重新下载安装。")
                    .setCancelable(false)
                    .setPositiveButton("退出", (d, w) -> finishAffinity())
                    .show();
        } catch (Exception e) {
            Log.e(TAG, "无法显示校验失败提示", e);
            finishAffinity();
        }
    }
}
