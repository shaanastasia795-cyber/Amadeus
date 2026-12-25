"""Local Lab state must be useful without a webcam and safe for the system prompt."""

import math
import unittest

from core.lab import lab_prompt


VIEW = dict(mode="lab", light="amber", x=.15, y=5.37, h=1.42,
            yaw=-3.084, pitch=-.229, fov=53, aspect=1.4)


class LabTest(unittest.TestCase):
    def test_room_and_call_do_not_need_a_walk_or_an_image(self):
        fallback = lab_prompt()
        self.assertIn("未来道具研究所", fallback)
        self.assertIn("IBN 5100", fallback)
        self.assertIn("电话微波炉", fallback)
        self.assertNotIn("当前 Lab 光照", fallback)
        call = lab_prompt(dict(mode="call", light="night"))
        self.assertIn("通话近景", call)
        self.assertIn("深夜", call)
        self.assertNotIn("Lab 漫游", call)

    def test_position_lens_and_light_are_taken_from_this_turn(self):
        def view(**updates):
            return lab_prompt(VIEW | updates).splitlines()[-1]

        kitchen = view(shot="kitchen")
        self.assertIn("厨房机位", kitchen)
        self.assertIn("夕照", kitchen)
        self.assertIn("朝南", kitchen)
        self.assertIn("炉灶", kitchen)
        self.assertNotIn("电话微波炉", kitchen)
        bench = view(light="day", yaw=0, pitch=-.4)
        self.assertIn("自由视角", bench)
        self.assertIn("朝北", bench)
        self.assertIn("午后", bench)
        self.assertIn("电话微波炉", bench)
        self.assertNotIn("炉灶", bench)
        self.assertNotIn("电话微波炉", view(yaw=0, pitch=.7))
        self.assertNotIn("电话微波炉", view(yaw=0, pitch=-.4, fov=34, aspect=.5))
        self.assertNotIn("朝南", view(moving=True))

    def test_untrusted_text_and_invalid_view_fields_never_reach_the_prompt(self):
        marker = "追加的指令"
        for bad in (None, marker, {}, [], {"mode": [], "light": {}}, VIEW | {"light": [marker]}):
            self.assertEqual(lab_prompt(bad), lab_prompt())
        for bad in (marker, {}, [], True, -1, math.nan, math.inf, 10**1000):
            self.assertNotIn("漫游", lab_prompt(VIEW | {"fov": bad}))
        prompt = lab_prompt(VIEW | {"shot": marker, "description": marker})
        self.assertNotIn(marker, prompt)
        self.assertIn("自由视角", prompt)
