"""Tests for pdiff. Run from the repository root with: python3 -m unittest discover tests"""

import contextlib
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest

from PIL import Image

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(REPO_ROOT, "pdiff.py")
sys.path.insert(0, REPO_ROOT)

import pdiff  # noqa: E402


def save_gradient(path, shift=0, flip=False):
    """Write a 64x64 horizontal gradient. Small shifts keep the hash, a flip inverts it."""
    image = Image.new("RGB", (64, 64))
    pixels = image.load()
    for x in range(64):
        value = (x * 4 + shift) % 256
        for y in range(64):
            pixels[(63 - x) if flip else x, y] = (value, value, value)
    image.save(path)


def save_bar(path):
    """Write a white image with a black bar, which differs moderately from the gradient."""
    image = Image.new("RGB", (64, 64), "white")
    for x in range(21):
        for y in range(64):
            image.putpixel((x, y), (0, 0, 0))
    image.save(path)


class PdiffTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.root = self.temp_dir.name
        self.images = os.path.join(self.root, "images")
        self.other = os.path.join(self.root, "other")
        os.makedirs(self.images)
        os.makedirs(self.other)
        save_gradient(os.path.join(self.images, "a.png"))
        save_gradient(os.path.join(self.images, "a_shifted.png"), shift=2)
        save_gradient(os.path.join(self.images, "flipped.png"), flip=True)
        save_bar(os.path.join(self.images, "bar.png"))
        save_gradient(os.path.join(self.other, "far.png"), flip=True)

    def image(self, name):
        return os.path.join(self.images, name)

    def run_process(self, **options):
        """Run ImageComparator.process() and return (exit code, stdout, stderr)."""
        comparator = pdiff.ImageComparator(**options)
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            exit_code = comparator.process()
        return exit_code, stdout.getvalue(), stderr.getvalue()

    def run_cli(self, *arguments):
        return subprocess.run([sys.executable, SCRIPT, *arguments], capture_output=True, text=True)


class ThresholdTests(PdiffTestCase):
    def test_default_reports_every_pair_sorted_by_difference(self):
        comparator = pdiff.ImageComparator([self.images])
        paths = [self.image(name) for name in sorted(os.listdir(self.images))]
        differences, num_comparisons, _ = comparator.compare_multiple_images(paths)
        self.assertEqual(num_comparisons, 6)
        self.assertEqual(len(differences), 6)
        values = [difference["difference"] for difference in differences]
        self.assertEqual(values, sorted(values))
        self.assertEqual(values[0], 0.0)
        self.assertEqual(values[-1], 100.0)

    def test_percent_is_the_maximum_allowed_difference(self):
        comparator = pdiff.ImageComparator([self.images], percent=20)
        paths = [self.image(name) for name in sorted(os.listdir(self.images))]
        differences, num_comparisons, _ = comparator.compare_multiple_images(paths)
        self.assertEqual(num_comparisons, 6)  # All pairs are compared, only matches are returned
        self.assertEqual(len(differences), 3)
        self.assertTrue(all(difference["difference"] <= 20 for difference in differences))

    def test_similar_caps_the_threshold_at_five_percent(self):
        self.assertEqual(pdiff.ImageComparator([self.images], similar=True).percent, 5)
        self.assertEqual(pdiff.ImageComparator([self.images], percent=2, similar=True).percent, 2)

    def test_every_image_is_hashed_once(self):
        comparator = pdiff.ImageComparator([self.images])
        paths = [self.image(name) for name in os.listdir(self.images)]
        comparator.compare_multiple_images(paths)
        self.assertEqual(set(comparator.phash_cache), set(paths))


class DirectoryModeTests(PdiffTestCase):
    def test_similar_output_lists_only_close_pairs(self):
        exit_code, stdout, _ = self.run_process(input_paths=[self.images], similar=True, show_id=True)
        self.assertEqual(exit_code, 0)
        lines = stdout.strip().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("ID: 1, Image 1: "))
        self.assertIn("Difference: 0.00%", lines[0])

    def test_no_match_prints_a_message(self):
        os.remove(self.image("a_shifted.png"))
        exit_code, stdout, _ = self.run_process(input_paths=[self.images], percent=0)
        self.assertEqual(exit_code, 0)
        self.assertIn("No images found that match the specified deviation of 0%.", stdout)

    def test_statistics_count_all_comparisons(self):
        _, stdout, _ = self.run_process(input_paths=[self.images], similar=True, show_stats=True)
        self.assertIn("Total number of comparisons: 6", stdout)

    def test_unreadable_image_is_skipped(self):
        with open(self.image("broken.jpg"), "w") as broken:
            broken.write("not an image")
        exit_code, stdout, stderr = self.run_process(input_paths=[self.images], similar=True)
        self.assertEqual(exit_code, 0)
        self.assertIn("Skipping", stderr)
        self.assertIn("broken.jpg", stderr)
        self.assertEqual(len(stdout.strip().splitlines()), 1)

    def test_errors_return_exit_code_one(self):
        empty = os.path.join(self.root, "empty")
        os.makedirs(empty)
        self.assertEqual(self.run_process(input_paths=[os.path.join(self.root, "missing")])[0], 1)
        self.assertEqual(self.run_process(input_paths=[empty])[0], 1)
        self.assertEqual(self.run_process(input_paths=[self.other])[0], 1)  # Only one image


class TwoImageModeTests(PdiffTestCase):
    def test_images_within_threshold(self):
        exit_code, stdout, _ = self.run_process(input_paths=[self.image("a.png"), self.image("a_shifted.png")], percent=5)
        self.assertEqual(exit_code, 0)
        self.assertIn("are within the specified deviation (Difference: 0.00%)", stdout)

    def test_different_images_are_reported(self):
        exit_code, stdout, _ = self.run_process(input_paths=[self.image("a.png"), self.image("flipped.png")], percent=5)
        self.assertEqual(exit_code, 0)
        self.assertIn("are different (Difference: 100.00%, allowed: 5%)", stdout)

    def test_detail_options_add_the_pair_details(self):
        _, stdout, _ = self.run_process(input_paths=[self.image("a.png"), self.image("bar.png")], show_pixel_size=True, show_file_size=True)
        lines = stdout.strip().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("Image 1 Dimensions: 64x64 px", lines[1])
        self.assertIn("Image 1 Size: ", lines[1])

    def test_missing_or_unreadable_file_is_an_error(self):
        exit_code, stdout, _ = self.run_process(input_paths=[self.image("a.png"), self.image("missing.png")])
        self.assertEqual(exit_code, 1)
        self.assertIn("does not exist", stdout)

        with open(self.image("broken.jpg"), "w") as broken:
            broken.write("not an image")
        exit_code, stdout, _ = self.run_process(input_paths=[self.image("a.png"), self.image("broken.jpg")])
        self.assertEqual(exit_code, 1)
        self.assertIn("could not be compared", stdout)


class ReportTests(PdiffTestCase):
    def test_csv_and_json_only_contain_matching_pairs(self):
        csv_file = os.path.join(self.root, "report.csv")
        json_file = os.path.join(self.root, "report.json")
        self.run_process(input_paths=[self.images], similar=True, show_id=True, output_file=csv_file, output_format="csv")
        self.run_process(input_paths=[self.images], similar=True, show_id=True, output_file=json_file, output_format="json")

        with open(csv_file, newline="", encoding="utf-8") as report:
            rows = list(csv.reader(report))
        self.assertEqual(rows[0], ["ID", "Image 1", "Image 2", "Difference (%)"])
        self.assertEqual(len(rows), 2)

        with open(json_file, encoding="utf-8") as report:
            data = json.load(report)
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]["Difference (%)"], "0.00%")

    def test_html_report_respects_similar_and_escapes_file_names(self):
        os.rename(self.image("a_shifted.png"), self.image("it's <b>.png"))
        html_file = os.path.join(self.root, "report.html")
        self.run_process(input_paths=[self.images], similar=True, output_file=html_file, output_format="html")

        with open(html_file, encoding="utf-8") as report:
            content = report.read()
        self.assertEqual(content.count("<img "), 2)  # One pair
        self.assertEqual(content.count("<table>"), 1)
        self.assertIn("src='images/it%27s%20%3Cb%3E.png'", content)
        self.assertIn("it&#x27;s &lt;b&gt;.png", content)
        self.assertNotIn("<b>", content)

    def test_html_report_uses_the_path_of_each_image(self):
        html_file = os.path.join(self.root, "report.html")
        self.run_process(input_paths=[self.image("flipped.png"), os.path.join(self.other, "far.png")], output_file=html_file, output_format="html")

        with open(html_file, encoding="utf-8") as report:
            content = report.read()
        self.assertIn("src='images/flipped.png'", content)
        self.assertIn("src='other/far.png'", content)


class RecursiveTests(PdiffTestCase):
    def setUp(self):
        super().setUp()
        nested = os.path.join(self.images, "sub", "deep")
        hidden = os.path.join(self.images, ".hidden")
        os.makedirs(nested)
        os.makedirs(hidden)
        save_gradient(os.path.join(nested, "a.png"), shift=1)
        save_gradient(os.path.join(hidden, "a.png"), shift=3)

    def test_subdirectories_are_ignored_by_default(self):
        _, stdout, _ = self.run_process(input_paths=[self.images], show_stats=True)
        self.assertIn("Total number of comparisons: 6", stdout)
        self.assertNotIn("sub", stdout)

    def test_recursive_includes_subdirectories_with_relative_names(self):
        _, stdout, _ = self.run_process(input_paths=[self.images], recursive=True, similar=True, show_stats=True)
        self.assertIn("Total number of comparisons: 10", stdout)  # 5 images, the hidden directory is left out
        self.assertIn(os.path.join("sub", "deep", "a.png"), stdout)
        self.assertNotIn(".hidden", stdout)

    def test_recursive_html_report_links_nested_images(self):
        html_file = os.path.join(self.root, "report.html")
        self.run_process(input_paths=[self.images], recursive=True, similar=True, output_file=html_file, output_format="html")
        with open(html_file, encoding="utf-8") as report:
            content = report.read()
        self.assertIn("src='images/sub/deep/a.png'", content)


class HashMethodTests(PdiffTestCase):
    def test_every_method_recognises_near_identical_images(self):
        for method in pdiff.HASH_METHODS:
            with self.subTest(method=method):
                comparator = pdiff.ImageComparator([self.images], hash_method=method)
                _, _, difference, _, _ = comparator.compare_images(self.image("a.png"), self.image("a_shifted.png"))
                self.assertEqual(difference, 0.0)

    def test_methods_rate_different_images_differently(self):
        results = {}
        for method in pdiff.HASH_METHODS:
            comparator = pdiff.ImageComparator([self.images], hash_method=method)
            results[method] = comparator.compare_images(self.image("a.png"), self.image("bar.png"))[2]
        self.assertGreater(len(set(results.values())), 1)
        self.assertTrue(all(0 < value <= 100 for value in results.values()))

    def test_unknown_method_is_rejected_on_the_command_line(self):
        result = self.run_cli("-i", self.images, "-m", "nohash")
        self.assertEqual(result.returncode, 2)


class HashTests(PdiffTestCase):
    def test_fixed_and_variable_length_digests(self):
        path = self.image("a.png")
        self.assertEqual(len(pdiff.calculate_hash(path, "md5")), 32)
        self.assertEqual(len(pdiff.calculate_hash(path, "sha256")), 64)
        self.assertEqual(len(pdiff.calculate_hash(path, "shake_128")), 64)
        self.assertEqual(len(pdiff.calculate_hash(path, "shake_256")), 128)


class CommandLineTests(PdiffTestCase):
    def test_successful_run(self):
        result = self.run_cli("-i", self.images, "-s", "-t")
        self.assertEqual(result.returncode, 0)
        self.assertIn("Difference (%)", result.stdout)

    def test_error_exit_codes(self):
        self.assertEqual(self.run_cli("-i", os.path.join(self.root, "missing")).returncode, 1)
        self.assertEqual(self.run_cli("-i", self.images, "-H", "nohash").returncode, 1)
        self.assertEqual(self.run_cli("-i", self.images, "-o", "xml", "report.xml").returncode, 1)

    def test_invalid_arguments(self):
        too_many = self.run_cli("-i", self.image("a.png"), self.image("bar.png"), self.image("flipped.png"))
        self.assertEqual(too_many.returncode, 2)
        self.assertIn("exactly two image files", too_many.stderr)
        self.assertEqual(self.run_cli("-i", self.images, "-p", "150").returncode, 2)


if __name__ == "__main__":
    unittest.main()
