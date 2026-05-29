"""
iCloud CalDAV 同步模块
负责从 iCloud 日历读取 / 写入日程
"""
import caldav
import json
import time
import threading
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse


class ICloudSync:
    def __init__(self, apple_id, app_password, caldav_url="https://caldav.icloud.com"):
        self.apple_id = apple_id
        self.app_password = app_password
        self.caldav_url = caldav_url
        self.client = None
        self.principal = None
        self._cache = {"events": [], "last_fetch": 0}
        self._lock = threading.Lock()

    def connect(self):
        """连接到 iCloud CalDAV 服务器"""
        self.client = caldav.DAVClient(
            url=self.caldav_url,
            username=self.apple_id,
            password=self.app_password,
        )
        self.principal = self.client.principal()
        print(f"[sync] 已连接 iCloud CalDAV, 用户: {self.apple_id}")
        return self.principal

    def _event_to_dict(self, event):
        """将 caldav Event 转为字典格式"""
        try:
            vevent = event.icalendar_instance.subcomponents[0] if event.icalendar_instance else None
        except Exception:
            vevent = None

        if vevent is None:
            return None

        uid = str(vevent.get("uid", ""))
        summary = str(vevent.get("summary", ""))
        description = str(vevent.get("description", ""))
        location = str(vevent.get("location", ""))

        dtstart = vevent.get("dtstart")
        dtend = vevent.get("dtend")

        # 处理日期时间
        def _dt_to_str(dt_val):
            if dt_val is None:
                return None
            dt = dt_val.dt
            if isinstance(dt, datetime):
                # 有时区信息
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.isoformat()
            elif isinstance(dt, date):
                return dt.isoformat()
            return str(dt)

        return {
            "uid": uid,
            "summary": summary,
            "description": description,
            "location": location,
            "dtstart": _dt_to_str(dtstart),
            "dtend": _dt_to_str(dtend),
            "url": str(event.url) if event.url else "",
        }

    def get_all_events(self, days_range=30):
        """
        获取所有日历的日程
        days_range: 获取前后多少天的日程
        """
        now = datetime.now(timezone.utc)
        start = now - timedelta(days=1)
        end = now + timedelta(days=days_range)

        all_events = []
        try:
            if self.principal is None:
                self.connect()

            calendars = self.principal.calendars()
            for cal in calendars:
                try:
                    events = cal.date_search(start=start, end=end, expand=True)
                    for event in events:
                        evt_dict = self._event_to_dict(event)
                        if evt_dict:
                            evt_dict["calendar_name"] = str(cal.name)
                            all_events.append(evt_dict)
                except Exception as e:
                    print(f"[sync] 读取日历 '{cal.name}' 时出错: {e}")

        except Exception as e:
            print(f"[sync] 获取日程失败: {e}")
            raise

        # 更新缓存
        with self._lock:
            self._cache["events"] = all_events
            self._cache["last_fetch"] = time.time()

        print(f"[sync] 成功获取 {len(all_events)} 条日程")
        return all_events

    def get_cached_events(self, max_age=60):
        """
        获取缓存的日程，超过 max_age 秒则重新拉取
        """
        with self._lock:
            age = time.time() - self._cache["last_fetch"]
            if age > max_age:
                # 缓存过期，需要重新获取
                return None, age

        return self._cache["events"], age

    def add_event(self, calendar_name, summary, dtstart_str, dtend_str,
                  description="", location=""):
        """
        向 iCloud 添加日程
        返回成功/失败
        """
        try:
            if self.principal is None:
                self.connect()

            cal = None
            calendars = self.principal.calendars()
            for c in calendars:
                if c.name == calendar_name:
                    cal = c
                    break

            if cal is None:
                # 如果找不到指定日历，就用第一个
                if calendars:
                    cal = calendars[0]
                else:
                    return {"success": False, "error": "没有找到日历"}

            # 解析时间
            from dateutil.parser import parse as dt_parse
            dtstart = dt_parse(dtstart_str)
            dtend = dt_parse(dtend_str)

            cal.save_event(
                dtstart=dtstart,
                dtend=dtend,
                summary=summary,
                description=description,
                location=location,
            )

            print(f"[sync] 已添加日程: {summary} ({dtstart_str})")
            return {"success": True, "message": "日程已添加"}

        except Exception as e:
            print(f"[sync] 添加日程失败: {e}")
            return {"success": False, "error": str(e)}

    def update_event(self, uid, summary=None, dtstart_str=None,
                     dtend_str=None, description=None, location=None):
        """
        更新 iCloud 日程（通过 UID 查找）
        """
        try:
            if self.principal is None:
                self.connect()

            # 搜索 UID
            all_events = self.get_all_events()
            target = None
            for evt in all_events:
                if evt["uid"] == uid:
                    target = evt
                    break

            if target is None:
                return {"success": False, "error": f"未找到 UID={uid} 的日程"}

            # 通过 URL 找到原始 event 对象
            calendars = self.principal.calendars()
            for cal in calendars:
                try:
                    events = cal.events()
                    for event in events:
                        try:
                            vevent = event.icalendar_instance.subcomponents[0]
                            if str(vevent.get("uid", "")) == uid:
                                # 更新字段
                                ical = event.icalendar_instance
                                comp = ical.subcomponents[0]

                                if summary is not None:
                                    comp["summary"] = summary
                                if description is not None:
                                    comp["description"] = description
                                if location is not None:
                                    comp["location"] = location
                                if dtstart_str and dtend_str:
                                    from dateutil.parser import parse
                                    from icalendar import vDatetime
                                    comp["dtstart"] = vDatetime(parse(dtstart_str))
                                    comp["dtend"] = vDatetime(parse(dtend_str))

                                event.save()
                                print(f"[sync] 已更新日程: {summary or uid}")
                                return {"success": True, "message": "日程已更新"}
                        except Exception:
                            continue
                except Exception:
                    continue

            return {"success": False, "error": "更新失败"}

        except Exception as e:
            print(f"[sync] 更新日程失败: {e}")
            return {"success": False, "error": str(e)}

    def delete_event(self, uid):
        """删除 iCloud 日程（通过 UID 查找）"""
        try:
            if self.principal is None:
                self.connect()

            calendars = self.principal.calendars()
            for cal in calendars:
                try:
                    events = cal.events()
                    for event in events:
                        try:
                            vevent = event.icalendar_instance.subcomponents[0]
                            if str(vevent.get("uid", "")) == uid:
                                event.delete()
                                print(f"[sync] 已删除日程 UID={uid}")
                                return {"success": True, "message": "日程已删除"}
                        except Exception:
                            continue
                except Exception:
                    continue

            return {"success": False, "error": f"未找到 UID={uid} 的日程"}

        except Exception as e:
            print(f"[sync] 删除日程失败: {e}")
            return {"success": False, "error": str(e)}


# 为了兼容 Python date 类型
from datetime import date
