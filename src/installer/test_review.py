from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from review import review
from test_target_policy import SOURCE, TARGET


class ReviewTests(unittest.TestCase):
    def test_displays_capacity_and_rejects_wrong_or_missing_confirmation(self):
        for answers in ([""], ["2"], ["1", "ERASE LIVE"], ["1", ""]):
            with self.subTest(answers=answers):
                output = []
                next_answer = iter(answers).__next__
                self.assertIsNone(review(lambda: SOURCE, lambda: (SOURCE, TARGET),
                                         4096, output.append, next_answer))
                self.assertIn("64,000,000,000 bytes", output[0])

    def test_insufficient_capacity_never_prompts(self):
        self.assertIsNone(review(lambda: SOURCE, lambda: (SOURCE, TARGET),
                                 TARGET.capacity + 1, lambda line: None,
                                 lambda: self.fail("unexpected input prompt")))

    def test_exact_confirmation_and_revalidated_topology(self):
        for changed in (TARGET, replace(TARGET, busy=True), replace(TARGET, capacity=5000)):
            with self.subTest(changed=changed):
                snapshots = iter(((SOURCE, TARGET), (SOURCE, changed))).__next__
                answers = iter(("1", "ERASE DRIVE-01")).__next__
                result = review(lambda: SOURCE, snapshots, 4096, lambda line: None, answers)
                self.assertEqual(result, TARGET if changed == TARGET else None)

    def test_disposable_source_target_and_sentinel_bytes_remain_unchanged(self):
        with TemporaryDirectory() as directory:
            paths = [Path(directory) / name for name in ("source.raw", "target.raw", "sentinel.raw")]
            before = [bytes([number]) * 4096 for number in range(3)]
            for path, data in zip(paths, before):
                path.write_bytes(data)
            answers = iter(("1", "ERASE DRIVE-01")).__next__
            self.assertEqual(review(lambda: SOURCE, lambda: (SOURCE, TARGET),
                                    4096, lambda line: None, answers), TARGET)
            self.assertEqual([path.read_bytes() for path in paths], before)
