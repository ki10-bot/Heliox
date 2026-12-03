"""Keep patch verification aligned with the release build's patch driver."""
import importlib.util
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location('heliox_verify', ROOT / 'scripts/verify.py')
VERIFY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(VERIFY)


def context_edges(hunk):
    """Return the unchanged context on each side of a unified-diff hunk."""
    changes = [i for i, line in enumerate(hunk) if line.startswith(('+', '-'))]
    if not changes:
        raise ValueError('hunk has no changes')
    return changes[0], len(hunk) - changes[-1] - 1


class PatchVerificationTests(unittest.TestCase):
    def test_heliox_uses_the_release_driver_without_fuzz_or_force(self):
        helium = ROOT / 'build/verify/helium-macos'
        tree = ROOT / 'build/verify/chromium'
        with mock.patch.object(VERIFY, 'run') as run:
            VERIFY.apply_heliox(tree, helium)
        run.assert_called_once_with(
            sys.executable, str(helium / 'helium-chromium/utils/patches.py'),
            'apply', '--no-fuzz', str(tree), str(ROOT / 'patches'),
            check=False, quiet=True)

    def test_heliox_driver_failure_is_not_hidden(self):
        failure = subprocess.CompletedProcess(['patches.py'], 1, 'Hunk FAILED')
        with mock.patch.object(VERIFY, 'run', return_value=failure):
            result = VERIFY.apply_heliox(ROOT / 'build/src', ROOT / 'build/helium-macos')
        self.assertEqual(result.returncode, 1)
        self.assertIn('Hunk FAILED', result.stdout)

    def test_upstream_sparse_preparation_respects_patch_bin(self):
        for binary in ('/usr/bin/patch', 'gpatch'):
            with self.subTest(binary=binary), \
                    mock.patch.dict(VERIFY.os.environ, {'PATCH_BIN': binary}), \
                    mock.patch.object(VERIFY, 'run') as run:
                VERIFY.apply(ROOT / 'build/src', ROOT / 'patches/example.patch')
                self.assertEqual(run.call_args.args[0], binary)

    def test_bridge_hunks_keep_full_context_for_apples_patch(self):
        text = (ROOT / 'patches/heliox/surface-materials.patch').read_text()
        bridge = text.split(
            '--- a/components/remote_cocoa/app_shim/native_widget_ns_window_bridge.h\n', 1)[1]
        hunks = []
        for section in re.split(r'^@@[^\n]*\n', bridge, flags=re.M)[1:]:
            hunk = []
            for line in section.splitlines():
                if line.startswith(('--- ', '+++ ')):
                    break
                if line.startswith((' ', '+', '-')):
                    hunk.append(line)
            hunks.append(hunk)
        self.assertEqual(len(hunks), 3)
        for hunk in hunks:
            with self.subTest(hunk=hunk):
                leading, trailing = context_edges(hunk)
                self.assertGreaterEqual(leading, 3)
                self.assertGreaterEqual(trailing, 3)

    def test_context_check_detects_the_original_one_sided_hunks(self):
        # Apple's patch treats these as EOF/BOF-anchored changes respectively,
        # not as safe insertions in the middle of a file as GNU patch does.
        self.assertEqual(context_edges([' existing;', '+', '+added;']), (1, 0))
        self.assertEqual(context_edges(['+added;', '+', ' existing;']), (0, 1))


if __name__ == '__main__':
    unittest.main()
