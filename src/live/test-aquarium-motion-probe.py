"""Fixture-only regressions for rejecting startup fades as aquarium motion."""
import unittest

from aquarium_motion_probe import Frame


def scene(shift=0, brightness=1, *, title_only=False):
    width, height = 384, 216
    pixels = bytearray()
    for y in range(height):
        for x in range(width):
            in_title = width * .3 < x < width * .7 and height * .4 < y < height * .6
            offset = shift if not title_only or in_title else 0
            column = x + offset
            rgb = ((column * 7 + y * 2) % 111 + 5, (column * 3 + y * 5) % 99 + 8,
                   (column * 4 + y * 3) % 103 + 6)
            pixels.extend(int(value * brightness) for value in rgb)
    return Frame(f"P6\n{width} {height}\n255\n".encode() + pixels)


class MotionTests(unittest.TestCase):
    def test_static_scene_and_uniform_brightening_have_no_spatial_motion(self):
        original = scene()
        self.assertEqual(original.movement(original), (0, 0))
        changed, cells = scene(brightness=.5).movement(original)
        self.assertGreater(changed, .9)
        self.assertEqual(cells, 0)

    def test_change_confined_to_central_title_is_rejected(self):
        changed, cells = scene(shift=4, title_only=True).movement(scene())
        self.assertGreater(changed, .02)
        self.assertEqual(cells, 0)

    def test_dim_moving_scene_remains_measurable(self):
        previous = scene(brightness=.25)
        self.assertTrue(previous.recognizable())
        for shift in (5, 10, 15):
            frame = scene(shift=shift, brightness=.25)
            self.assertTrue(frame.recognizable())
            changed, cells = frame.movement(previous)
            self.assertGreater(changed, .02)
            self.assertGreaterEqual(cells, 3)
            previous = frame


if __name__ == "__main__":
    unittest.main()
