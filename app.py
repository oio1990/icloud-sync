"""
iCloud 日历同步桥 - Web API
部署到 PythonAnywhere 的 Flask 应用
"""
import os
import json
import time
import threading
from flask import Flask, jsonify, request, render_template_string

from sync import ICloudSync

app = Flask(__name__)

# ============================================================
# 配置区域 - 部署时替换为你的真实信息
# ============================================================
CONFIG = {
    "apple_id": os.environ.get("ICLOUD_APPLE_ID", "407251311@qq.com"),
    "app_password": os.environ.get("ICLOUD_APP_PASSWORD", "gilu-jlqi-ndet-eala"),
    "api_key": os.environ.get("API_KEY", "change-me-to-a-random-string"),
    "sync_interval": int(os.environ.get("SYNC_INTERVAL", "60")),  # 缓存有效期（秒）
}

# ============================================================
# 初始化同步客户端
# ============================================================
syncer = None
syncer_lock = threading.Lock()


def get_syncer():
    """延迟初始化同步客户端"""
    global syncer
    if syncer is None:
        with syncer_lock:
            if syncer is None:
                syncer = ICloudSync(
                    apple_id=CONFIG["apple_id"],
                    app_password=CONFIG["app_password"],
                )
                syncer.connect()
    return syncer


# ============================================================
# 后台自动刷新
# ============================================================
_last_auto_refresh = 0


def auto_refresh_if_needed():
    """如果缓存超过 sync_interval 秒，自动刷新"""
    global _last_auto_refresh
    now = time.time()
    interval = CONFIG["sync_interval"]

    if now - _last_auto_refresh > interval:
        _last_auto_refresh = now
        try:
            s = get_syncer()
            s.get_all_events()
            print(f"[auto] 后台刷新完成")
        except Exception as e:
            print(f"[auto] 后台刷新失败: {e}")
            _last_auto_refresh = 0  # 下次重试


# ============================================================
# API 接口
# ============================================================

def check_api_key():
    """验证 API Key"""
    key = request.args.get("key", "") or request.headers.get("X-API-Key", "")
    if key != CONFIG["api_key"]:
        return False
    return True


@app.route("/")
def index():
    """首页 - 健康检查"""
    status = "运行中"
    try:
        s = get_syncer()
        events, age = s.get_cached_events(max_age=999999)
        event_count = len(events) if events else 0
    except Exception as e:
        status = f"错误: {e}"
        event_count = 0

    html = """
    <!DOCTYPE html>
    <html lang="zh">
    <head>
        <meta charset="UTF-8">
        <title>iCloud 日历同步桥</title>
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <style>
            * { margin: 0; padding: 0; box-sizing: border-box; }
            body { font-family: -apple-system, sans-serif; background: #1a1a2e; color: #eaeaea;
                   min-height: 100vh; display: flex; justify-content: center; align-items: center; }
            .card { background: #16213e; border-radius: 16px; padding: 40px;
                    max-width: 500px; width: 90%; text-align: center; box-shadow: 0 20px 60px rgba(0,0,0,0.3); }
            .status { display: inline-block; width: 12px; height: 12px; border-radius: 50%;
                      background: #4ade80; margin-right: 8px; animation: pulse 2s infinite; }
            @keyframes pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.4; } }
            h1 { font-size: 24px; margin-bottom: 16px; }
            .info { color: #94a3b8; font-size: 14px; margin: 8px 0; }
            .code { background: #0f172a; padding: 4px 10px; border-radius: 6px;
                    font-family: monospace; font-size: 13px; color: #7dd3fc; }
        </style>
    </head>
    <body>
        <div class="card">
            <h1><span class="status"></span>iCloud 日历同步桥</h1>
            <p class="info">状态: {{ status }}</p>
            <p class="info">同步账号: <span class="code">{{ apple_id }}</span></p>
            <p class="info">缓存日程: <span class="code">{{ event_count }} 条</span></p>
            <p class="info">同步间隔: <span class="code">{{ interval }} 秒</span></p>
            <p style="margin-top: 24px; color: #64748b; font-size: 12px;">
                API: GET /api/events?key=YOUR_KEY
            </p>
        </div>
    </body>
    </html>
    """
    return render_template_string(
        html,
        status=status,
        apple_id=CONFIG["apple_id"],
        event_count=event_count,
        interval=CONFIG["sync_interval"],
    )


@app.route("/api/events")
def get_events():
    """
    获取所有日历日程
    GET /api/events?key=YOUR_KEY
    返回 JSON 日程列表
    """
    if not check_api_key():
        return jsonify({"error": "无效的 API Key"}), 403

    # 自动刷新缓存
    auto_refresh_if_needed()

    try:
        s = get_syncer()
        # 先尝试从缓存获取
        events, age = s.get_cached_events(max_age=CONFIG["sync_interval"])

        if events is None:
            # 缓存过期，强制刷新
            events = s.get_all_events()
            age = 0

        return jsonify({
            "success": True,
            "count": len(events),
            "cache_age_seconds": round(age, 1),
            "events": events,
            "server_time": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/events", methods=["POST"])
def add_event():
    """
    添加日程到 iCloud
    POST /api/events?key=YOUR_KEY
    Body: JSON
    {
        "summary": "会议",
        "dtstart": "2026-05-30T14:00:00+08:00",
        "dtend": "2026-05-30T15:00:00+08:00",
        "description": "备注",
        "location": "地点",
        "calendar_name": "日历名称"
    }
    """
    if not check_api_key():
        return jsonify({"error": "无效的 API Key"}), 403

    data = request.get_json()
    if not data:
        return jsonify({"error": "请提供 JSON 数据"}), 400

    required = ["summary", "dtstart", "dtend"]
    for field in required:
        if field not in data:
            return jsonify({"error": f"缺少必填字段: {field}"}), 400

    try:
        s = get_syncer()
        result = s.add_event(
            calendar_name=data.get("calendar_name", ""),
            summary=data["summary"],
            dtstart_str=data["dtstart"],
            dtend_str=data["dtend"],
            description=data.get("description", ""),
            location=data.get("location", ""),
        )
        return jsonify(result), 200 if result["success"] else 500
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/events/<uid>", methods=["PUT"])
def update_event(uid):
    """
    更新日程
    PUT /api/events/USBQyH?key=YOUR_KEY
    Body: JSON（只需要传要更新的字段）
    """
    if not check_api_key():
        return jsonify({"error": "无效的 API Key"}), 403

    data = request.get_json() or {}
    try:
        s = get_syncer()
        result = s.update_event(
            uid=uid,
            summary=data.get("summary"),
            dtstart_str=data.get("dtstart"),
            dtend_str=data.get("dtend"),
            description=data.get("description"),
            location=data.get("location"),
        )
        return jsonify(result), 200 if result["success"] else 500
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/events/<uid>", methods=["DELETE"])
def delete_event(uid):
    """
    删除日程
    DELETE /api/events/USBQyH?key=YOUR_KEY
    """
    if not check_api_key():
        return jsonify({"error": "无效的 API Key"}), 403

    try:
        s = get_syncer()
        result = s.delete_event(uid)
        return jsonify(result), 200 if result["success"] else 500
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


@app.route("/api/refresh")
def force_refresh():
    """手动强制刷新缓存"""
    if not check_api_key():
        return jsonify({"error": "无效的 API Key"}), 403

    try:
        s = get_syncer()
        events = s.get_all_events()
        return jsonify({
            "success": True,
            "count": len(events),
            "message": f"刷新成功，共 {len(events)} 条日程",
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 500


# ============================================================
# PythonAnywhere 启动入口
# ============================================================
if __name__ == "__main__":
    # 本地测试用
    app.run(host="0.0.0.0", port=8080, debug=True)
