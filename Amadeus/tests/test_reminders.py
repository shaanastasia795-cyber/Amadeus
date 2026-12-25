import unittest
from datetime import datetime
from unittest.mock import patch

from core.reminders import parse_reminder


class ReminderTests(unittest.TestCase):
    now = datetime(2026, 12, 24, 10, 5, 6, 500000).timestamp()

    def test_duration(self):
        for text, title, seconds in (
            ("十分钟后提醒我喝水", "喝水", 600),
            ("提醒我过半小时起来散步。", "起来散步", 1800),
            ("再过两分钟提醒我喝水", "喝水", 120),
            ("提醒我 10 分钟后，看看窗外", "看看窗外", 600),
            ("请在一刻钟之后提醒我写实验报告", "写实验报告", 900),
            ("一个半小时后提醒我去取快递！", "去取快递", 5400),
            ("过1小时20分30秒提醒我回家", "回家", 4830),
            ("请帮我在两秒钟后提醒我测试", "测试", 2),
            ("提醒我，０．５个小时后喝茶。", "喝茶", 1800),
            ("请提醒我复习生物，二十分钟后", "复习生物", 1200),
            ("两天后提醒我收拾书包", "收拾书包", 172800),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_reminder(text, self.now), (title, self.now + seconds))

    def test_calendar(self):
        for text, title, when in (
            ("明天下午三点提醒我去开会", "去开会", "2026-12-25 15:00"),
            ("提醒我明早8点起床", "起床", "2026-12-25 08:00"),
            ("请你在明天上午八点半准时提醒我出门", "出门", "2026-12-25 08:30"),
            ("今晚七点一刻，提醒我给爸妈打电话", "给爸妈打电话", "2026-12-24 19:15"),
            ("提醒我今天中午十二点吃饭", "吃饭", "2026-12-24 12:00"),
            ("提醒我后天下午三点二十五分开会", "开会", "2026-12-26 15:25"),
            ("两天后上午十点提醒我去超市", "去超市", "2026-12-26 10:00"),
            ("2027-01-01T00:00:01提醒我跨年", "跨年", "2027-01-01 00:00:01"),
            ("提醒我 2027/1/1 13:20 写日记", "写日记", "2027-01-01 13:20"),
            ("12月25号下午五点三刻提醒我收工", "收工", "2026-12-25 17:45"),
            ("提醒我二〇二七年一月十日凌晨一点关电脑", "关电脑", "2027-01-10 01:00"),
            ("请在2028年2月29日 9:00提醒我拍照", "拍照", "2028-02-29 09:00"),
            ("下周三下午三点提醒我做实验", "做实验", "2026-12-30 15:00"),
            ("提醒我星期五早上六点起床", "起床", "2026-12-25 06:00"),
        ):
            with self.subTest(text=text):
                self.assertEqual(parse_reminder(text, self.now), (title, datetime.fromisoformat(when).timestamp()))

    def test_irrelevant_requests_never_schedule(self):
        for text in (
            "今天的提醒有哪些？", "我明天三点开会。", "明早提醒我们起床",
            "十分钟后提醒我喝水吗？", "能不能明天八点提醒我到校", "你每天都会提醒我吗",
            "如果十分钟后提醒我喝水，那就有趣了", "比如说明天八点提醒我起床",
            "不要提醒我明天早上起床", "取消十分钟后提醒我喝水", "取消提醒",
            "十分钟后提醒我喝水，不用了。", "明天八点别再提醒我起床",
            "明天八点提醒我喝水的提醒请删掉", "我说的“十分钟后提醒我喝水”是例子",
            "他明天三点提醒我去开会", "你每次都会提醒我这些",
        ):
            with self.subTest(text=text):
                self.assertIsNone(parse_reminder(text, self.now))

    def test_invalid_times_are_actionable(self):
        for text in (
            "提醒我", "提醒我喝水", "提醒我明天起床", "十分钟后提醒我",
            "明天晚上提醒我喝水", "2027年2月29日下午3点提醒我出发",
            "明早28点提醒我起床", "提醒我明早8:95出门", "提醒我明天8:001出门",
            "昨天八点提醒我打卡", "今天上午八点提醒我开会", "八点提醒我开会",
            "0秒后提醒我喝水", "每天早上七点提醒我起床",
            "十分钟后提醒我看书，五分钟后提醒我喝茶", "提醒我明天8点到9点看书",
        ):
            with self.subTest(text=text):
                with self.assertRaisesRegex(ValueError, "[一-鿿]"):
                    parse_reminder(text, self.now)

    def test_current_time_is_used_by_default(self):
        with patch("core.reminders.time.time", return_value=self.now):
            self.assertEqual(parse_reminder("一分钟后提醒我散步"), ("散步", self.now + 60))


if __name__ == "__main__":
    unittest.main()
