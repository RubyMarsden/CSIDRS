import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from model import sidrs_model


class FileImportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.signals = self.patch_model("signals")
        self.make_spot = self.patch_model("Spot")
        self.make_spot.side_effect = lambda filename, rows, isotopes: SimpleNamespace(
            filename=filename, sample_name=Path(filename).stem.split("@")[0].split("_")[-1],
            number_of_count_measurements=int(rows[0][0]))
        self.conditions = self.patch_model("get_analytical_conditions_data_from_asc_file")
        self.model = sidrs_model.SidrsModel()

    def patch_model(self, name):
        replacement = patch.object(sidrs_model, name)
        self.addCleanup(replacement.stop)
        return replacement.start()

    def file(self, name, cycles=3):
        path = self.folder / name
        path.write_text(f"{cycles}\t{name}")
        return str(path)

    def test_skip_duplicates_across_and_within_selections(self):
        first = self.file("A@1.asc")
        second = self.file("B@1.asc")
        third = self.file("A@2.asc")
        self.model.import_all_files([first])
        self.model.import_all_files([first, second, third, second])

        expected = [first, second, third]
        self.assertEqual(self.model.imported_files, expected)
        self.assertEqual([call.args[0] for call in self.make_spot.call_args_list], expected)
        samples = self.model.get_samples_by_name()
        self.assertEqual([spot.filename for spot in samples["A"].spots], [first, third])
        self.assertEqual([spot.filename for spot in samples["B"].spots], [second])
        self.assertEqual(self.conditions.call_count, 2)
        self.conditions.assert_called_with([["3", "B@1.asc"]])

    def test_duplicate_only_selection_is_a_no_op(self):
        first = self.file("A@1.asc")
        self.model.import_all_files([first])
        self.signals.reset_mock()
        self.model.import_all_files([first])
        self.make_spot.assert_called_once()
        self.conditions.assert_called_once()
        self.signals.importedFilesUpdated.emit.assert_not_called()
        self.signals.sampleNamesUpdated.emit.assert_not_called()

    def test_repeated_path_in_first_selection_is_read_once(self):
        first = self.file("A@1.asc")
        self.model.import_all_files([first, first])
        self.assertEqual(self.model.imported_files, [first])
        self.make_spot.assert_called_once()

    def test_more_files_for_a_renamed_sample_keep_its_name(self):
        first = self.file("mount_A@1.asc")
        self.model.import_all_files([first, self.file("mount_B@1.asc")])
        self.model.rename_and_merge_samples([("A", "renamed")], [])
        second = self.file("mount_A@2.asc")
        self.model.import_all_files([first, second])
        samples = self.model.get_samples_by_name()
        self.assertEqual([spot.filename for spot in samples["renamed"].spots], [first, second])
        for spot in samples["renamed"].spots:
            self.assertIs(samples[spot.sample_name], samples["renamed"])

    def test_new_sample_cannot_silently_replace_a_renamed_sample(self):
        first = self.file("A@1.asc")
        second = self.file("B@1.asc")
        self.model.import_all_files([first])
        self.model.rename_and_merge_samples([("A", "B")], [])
        original = self.model.get_samples_by_name()["B"]
        with self.assertRaisesRegex(ValueError, "B.*already in use"):
            self.model.import_all_files([first, second])
        self.assertEqual(self.model.imported_files, [first])
        self.assertEqual(self.model.get_samples(), [original])
        self.assertEqual([spot.filename for spot in original.spots], [first])
        self.model.rename_and_merge_samples([("B", "renamed")], [])
        self.model.import_all_files([first, second])
        samples = self.model.get_samples_by_name()
        self.assertIs(samples["renamed"], original)
        self.assertEqual([spot.filename for spot in samples["B"].spots], [second])

    def test_empty_selection_still_reports_an_error(self):
        with self.assertRaisesRegex(Exception, "No sample names"):
            self.model.import_all_files([])

    def test_bad_input_is_not_silently_skipped_or_marked_as_imported(self):
        first = self.file("A@1.asc")
        self.model.import_all_files([first])
        with self.assertRaisesRegex(Exception, "Unexpected filename"):
            self.model.import_all_files([first, self.file("invalid.asc")])
        with self.assertRaisesRegex(Exception, "different numbers of cycles"):
            self.model.import_all_files([first, self.file("A@2.asc", cycles=4)])
        with self.assertRaises(FileNotFoundError):
            self.model.import_all_files([first, str(self.folder / "missing@1.asc")])
        self.assertEqual(self.model.imported_files, [first])
        self.assertEqual(len(self.model.get_all_spots()), 1)
        self.model.import_all_files([first, self.file("A@2.asc")])
        self.assertEqual(len(self.model.get_all_spots()), 2)
