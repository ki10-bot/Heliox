import hashlib
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECK_PHASE = ROOT / 'scripts/check-phase-status.sh'
CHECK_ASSETS = ROOT / 'scripts/validate-release-assets.py'


class PhaseStatusTests(unittest.TestCase):
    def check(self, status, packaged, last):
        return subprocess.run(['bash', str(CHECK_PHASE), status, packaged, last, 'arm64'],
                              text=True, capture_output=True)

    def test_valid_outcomes(self):
        for args in [('running', 'false', 'false'), ('finished', 'true', 'false'),
                     ('finished', 'true', 'true')]:
            with self.subTest(args=args):
                self.assertEqual(self.check(*args).returncode, 0)

    def test_final_running_fails_with_context(self):
        result = self.check('running', 'false', 'true')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('arm64', result.stderr)
        self.assertIn('last allowed phase', result.stderr)

    def test_missing_or_inconsistent_status_fails(self):
        for args in [('', 'false', 'false'), ('finished', 'false', 'false'),
                     ('running', 'true', 'false'), ('error', 'false', 'false'),
                     ('finished', 'true', '')]:
            with self.subTest(args=args):
                self.assertNotEqual(self.check(*args).returncode, 0)

    def test_workflow_is_bounded_and_uses_the_guard(self):
        workflow = (ROOT / '.github/workflows/build-arch.yml').read_text()
        phases = re.findall(r'^  phase_(\d+):\n(.*?)(?=\n  (?:phase_\d+:|#)|\Z)',
                            workflow, re.M | re.S)
        self.assertEqual([int(n) for n, _ in phases], list(range(1, 11)))
        for index, (_, body) in enumerate(phases):
            if index:
                previous = f'phase_{index:02}'
                self.assertIn(f'needs: {previous}', body)
                self.assertIn(f"needs.{previous}.outputs.status == 'running'", body)
                self.assertIn('resume: true', body)
            self.assertEqual('last_phase: true' in body, index == len(phases) - 1)
        self.assertIn('scripts/pack-resources.sh', workflow)
        phase = (ROOT / '.github/workflows/build-phase.yml').read_text()
        self.assertIn('status: ${{ steps.build.outputs.status }}', phase)
        self.assertIn('PACKAGED: ${{ steps.package.outputs.packaged }}', phase)
        self.assertIn('LAST_PHASE: ${{ inputs.last_phase }}', phase)
        self.assertIn('scripts/configure-build.sh', phase)
        self.assertIn('scripts/run-build-phase.sh', phase)
        self.assertIn('scripts/collect-logs.sh', phase)
        self.assertNotIn('SCCACHE_DIR', phase)
        self.assertLess(phase.index('name: Upload unfinished build'), phase.index('name: Validate phase outcome'))
        self.assertIn('scripts/check-phase-status.sh', phase)


class PackagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)
        (self.workspace / 'build/src/out/Default').mkdir(parents=True)
        (self.workspace / 'build/src/data').write_text('checkpoint data')
        (self.workspace / 'build.log').write_text('log')
        self.bin = self.workspace / 'bin'
        self.bin.mkdir()
        self.stub('gsync', 'exit 0')
        self.stub('xattr', 'exit 0')
        self.stub('zstd', (
            'out=""\n'
            'while [ $# -gt 0 ]; do\n'
            '  if [ "$1" = -o ]; then out="$2"; shift 2; else shift; fi\n'
            'done\n'
            'cat > "$out"'
        ))
        self.output = self.workspace / 'output'

    def stub(self, name, body):
        path = self.bin / name
        path.write_text(f'#!/bin/sh\n{body}\n')
        path.chmod(0o755)

    def package(self):
        env = os.environ.copy()
        env['PATH'] = f"{self.bin}:{env['PATH']}"
        env['GITHUB_OUTPUT'] = str(self.output)
        return subprocess.run(['bash', str(ROOT / 'scripts/package.sh'), 'arm64'],
                              cwd=self.workspace, env=env, text=True, capture_output=True)

    def test_unfinished_build_is_checkpointed_not_packaged(self):
        data_file = self.workspace / 'build/src/data'
        mtime_ns = 1_764_201_234_567_891_234
        os.utime(data_file, ns=(mtime_ns, mtime_ns))
        out_dir = self.workspace / 'build/src/out/Default'
        (out_dir / 'siso_output').write_text('22780 done')
        real_siso_info = self.workspace / 'tmp_siso.INFO'
        real_siso_info.write_text('load state done: ninvalidate:0')
        (out_dir / 'siso.INFO').symlink_to(real_siso_info)
        (out_dir / 'siso.0.INFO').symlink_to(self.workspace / 'missing_previous_vm.INFO')

        result = self.package()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('packaged=false', self.output.read_text())
        archive = self.workspace / 'upload_part_build/build_src.tar.zst'
        self.assertTrue(archive.is_file())
        self.assertTrue((self.workspace / 'upload_part_build/sums.txt').is_file())
        self.assertFalse((self.workspace / 'release_asset').exists())

        # Siso diagnostics (including symlinked siso.INFO) are dereferenced into upload_logs.
        self.assertEqual((self.workspace / 'upload_logs/siso_output').read_text(), '22780 done')
        self.assertEqual((self.workspace / 'upload_logs/siso.INFO').read_text(),
                         'load state done: ninvalidate:0')
        self.assertFalse((self.workspace / 'upload_logs/siso.INFO').is_symlink())

        # Unpacking the PAX checkpoint preserves exact nanosecond mtimes required by Siso HashFS.
        unpack_dir = self.workspace / 'unpacked'
        unpack_dir.mkdir()
        subprocess.run(['tar', '-C', str(unpack_dir), '-xf', str(archive)], check=True)
        self.assertEqual((unpack_dir / 'src/data').stat().st_mtime_ns, mtime_ns)

    def test_finished_build_requires_nonempty_dmg(self):
        (self.workspace / 'build_finished_arm64.log').write_text('finished')
        packager = self.workspace / 'sign_and_package_app.sh'
        packager.write_text('#!/bin/sh\nprintf image > "$OUT_DMG_PATH"\n')
        packager.chmod(0o755)
        result = self.package()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('packaged=true', self.output.read_text())
        self.assertTrue((self.workspace / 'release_asset/heliox-arm64.dmg.sha256').is_file())
        self.output.unlink()
        packager.write_text('#!/bin/sh\n: > "$OUT_DMG_PATH"\n')
        result = self.package()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('non-empty disk image', result.stderr)
        self.assertFalse(self.output.exists())


class BuildPhaseScriptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)
        self.bin = self.workspace / 'bin'
        self.bin.mkdir()
        self.stub('zstd', (
            'out=""\n'
            'while [ $# -gt 0 ]; do\n'
            '  if [ "$1" = -o ]; then out="$2"; shift 2; else shift; fi\n'
            'done\n'
            'cat > "$out"'
        ))
        self.output = self.workspace / 'github_output'

    def stub(self, name, body):
        path = self.bin / name
        path.write_text(f'#!/bin/sh\n{body}\n')
        path.chmod(0o755)

    def env(self):
        env = os.environ.copy()
        env['PATH'] = f"{self.bin}:{env['PATH']}"
        env['GITHUB_OUTPUT'] = str(self.output)
        env['RUNNER_TEMP'] = str(self.workspace / 'runner_temp')
        Path(env['RUNNER_TEMP']).mkdir(exist_ok=True)
        return env

    def test_pack_resources_excludes_epoch_and_git_and_preserves_ns_mtime(self):
        src = self.workspace / 'pack_root'
        for d in ('.git', 'helium-chromium/.git', 'heliox/.git', 'build/src'):
            (src / d).mkdir(parents=True)
        (src / '.git/HEAD').write_text('ref')
        (src / 'helium-chromium/.git/HEAD').write_text('ref')
        (src / 'heliox/.git/HEAD').write_text('ref')
        (src / 'epoch_job_start.txt').write_text('1000000000\n')
        (src / 'retrieve.log').write_text('retrieved\n')
        source_file = src / 'build/src/main.cc'
        source_file.write_text('int main() {}\n')
        mtime_ns = 1_764_200_111_987_654_321
        os.utime(source_file, ns=(mtime_ns, mtime_ns))

        result = subprocess.run(['bash', str(ROOT / 'scripts/pack-resources.sh')],
                                cwd=src, env=self.env(), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)

        phase1 = self.workspace / 'phase1'
        phase1.mkdir()
        (phase1 / 'epoch_job_start.txt').write_text('2000000000\n')
        for item in (src / 'upload_build_resources').iterdir():
            (phase1 / item.name).write_bytes(item.read_bytes())

        subprocess.run(['sha256sum', '-c', 'build_resources_sums.txt'],
                       cwd=phase1, check=True, capture_output=True)
        subprocess.run(['tar', '-xf', 'build_resources.tar.zst'], cwd=phase1, check=True)
        self.assertEqual((phase1 / 'epoch_job_start.txt').read_text(), '2000000000\n')
        self.assertFalse((phase1 / '.git').exists())
        self.assertFalse((phase1 / 'helium-chromium/.git').exists())
        self.assertFalse((phase1 / 'heliox/.git').exists())
        self.assertFalse((phase1 / 'build_resources.tar.zst').is_dir())
        self.assertEqual((phase1 / 'build/src/main.cc').stat().st_mtime_ns, mtime_ns)

    def test_configure_strips_sccache_and_disables_debug_symbols(self):
        (self.workspace / 'devutils').mkdir()
        (self.workspace / 'build/src/out/Default').mkdir(parents=True)
        gn_marker = self.workspace / 'gn_called'
        (self.workspace / 'devutils/shared.sh').write_text(
            '_src_dir="$_root_dir/build/src"\n'
            '_out_dir="$_src_dir/out/Default"\n'
            'write_gn_args() {\n'
            '  cat > "$_out_dir/args.gn" <<EOF\n'
            'target_cpu = "$1"\n'
            'cc_wrapper="sccache"\n'
            'symbol_level=1\n'
            'chrome_pgo_phase=2\n'
            'EOF\n'
            '}\n'
            f'gn_gen() {{ cp "$_out_dir/args.gn" "{gn_marker}"; }}\n'
        )
        result = subprocess.run(['bash', str(ROOT / 'scripts/configure-build.sh'), 'arm64'],
                                cwd=self.workspace, env=self.env(), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        args_gn = gn_marker.read_text()
        self.assertNotIn('cc_wrapper', args_gn)
        self.assertIn('symbol_level=0', args_gn)
        self.assertIn('enable_dsyms=false', args_gn)
        self.assertIn('chrome_pgo_phase=2', args_gn)

    def setup_build_workspace(self, autoninja_exit_code, start_offset=-120):
        (self.workspace / 'devutils').mkdir(exist_ok=True)
        depot = self.workspace / 'build/src/third_party/depot_tools'
        depot.mkdir(parents=True, exist_ok=True)
        (self.workspace / 'build/src/out/Default').mkdir(parents=True, exist_ok=True)
        args_record = self.workspace / 'autoninja_args.txt'
        (depot / 'autoninja.py').write_text(
            'import pathlib, sys\n'
            f'pathlib.Path({str(args_record)!r}).write_text(" ".join(sys.argv[1:]))\n'
            f'sys.exit({autoninja_exit_code})\n'
        )
        (self.workspace / 'devutils/shared.sh').write_text(
            '_src_dir="$_root_dir/build/src"\n'
            '_out_dir="$_src_dir/out/Default"\n'
            '_depot_tools_dir="$_src_dir/third_party/depot_tools"\n'
            '_siso_path="$_src_dir/third_party/siso/cipd/siso"\n'
        )
        import time
        (self.workspace / 'epoch_job_start.txt').write_text(f'{int(time.time()) + start_offset}\n')
        # Pass through timeout directly so tests run instantaneously.
        self.stub('timeout', 'shift 5; exec "$@"')
        return args_record

    def test_run_build_phase_omits_chromedriver_and_handles_timeout_and_finish(self):
        # Case 1: Phase timeout (exit 124) -> exits 0, status=running, no build_finished log.
        args_record = self.setup_build_workspace(124)
        result = subprocess.run(['bash', str(ROOT / 'scripts/run-build-phase.sh'), 'arm64'],
                                cwd=self.workspace, env=self.env(), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('chrome chrome/installer/mac', args_record.read_text())
        self.assertNotIn('chromedriver', args_record.read_text())
        self.assertEqual(self.output.read_text().strip(), 'status=running')
        self.assertFalse((self.workspace / 'build_finished_arm64.log').exists())

        # Case 2: Build completes (exit 0) -> exits 0, final status=finished, writes build_finished log.
        self.output.unlink()
        self.setup_build_workspace(0)
        result = subprocess.run(['bash', str(ROOT / 'scripts/run-build-phase.sh'), 'arm64'],
                                cwd=self.workspace, env=self.env(), text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.output.read_text().strip().endswith('status=finished'))
        self.assertTrue((self.workspace / 'build_finished_arm64.log').is_file())

        # Case 3: Real build failure (exit 1) -> propagates non-zero exit.
        (self.workspace / 'build_finished_arm64.log').unlink()
        self.output.unlink()
        self.setup_build_workspace(1)
        result = subprocess.run(['bash', str(ROOT / 'scripts/run-build-phase.sh'), 'arm64'],
                                cwd=self.workspace, env=self.env(), text=True, capture_output=True)
        self.assertEqual(result.returncode, 1)
        self.assertFalse((self.workspace / 'build_finished_arm64.log').exists())

        # Case 4: Expired job budget (remaining_time <= 0) -> fails closed immediately.
        self.output.unlink()
        self.setup_build_workspace(0, start_offset=-20000)
        result = subprocess.run(['bash', str(ROOT / 'scripts/run-build-phase.sh'), 'arm64'],
                                cwd=self.workspace, env=self.env(), text=True, capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('No build time left', result.stderr)


class ReleaseAssetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.dist = Path(self.temp.name) / 'dist'
        self.dist.mkdir()

    def add_arch(self, arch):
        name = f'heliox-{arch}.dmg'
        data = f'image for {arch}'.encode()
        (self.dist / name).write_bytes(data)
        (self.dist / f'{name}.sha256').write_text(f'{hashlib.sha256(data).hexdigest()}  {name}\n')

    def validate(self):
        return subprocess.run([sys.executable, str(CHECK_ASSETS), str(self.dist)],
                              text=True, capture_output=True)

    def test_empty_and_partial_dist_fail(self):
        result = self.validate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('heliox-arm64.dmg', result.stderr)
        self.assertIn('heliox-x86_64.dmg.sha256', result.stderr)
        self.add_arch('arm64')
        self.assertNotEqual(self.validate().returncode, 0)

    def test_two_valid_architectures_pass(self):
        self.add_arch('arm64')
        self.add_arch('x86_64')
        self.assertEqual(self.validate().returncode, 0)

    def test_extra_missing_empty_or_corrupt_fails(self):
        self.add_arch('arm64')
        self.add_arch('x86_64')
        extra = self.dist / 'other.dmg'
        extra.write_bytes(b'extra')
        self.assertNotEqual(self.validate().returncode, 0)
        extra.unlink()
        checksum = self.dist / 'heliox-arm64.dmg.sha256'
        original = checksum.read_text()
        checksum.unlink()
        self.assertNotEqual(self.validate().returncode, 0)
        checksum.write_text(original.replace('heliox-arm64', 'heliox-x86_64'))
        self.assertNotEqual(self.validate().returncode, 0)
        checksum.write_text(original)
        dmg = self.dist / 'heliox-arm64.dmg'
        dmg.write_bytes(b'wrong')
        self.assertNotEqual(self.validate().returncode, 0)
        dmg.write_bytes(b'')
        self.assertNotEqual(self.validate().returncode, 0)

    def test_release_invokes_validator_before_explicit_assets(self):
        workflow = (ROOT / '.github/workflows/release.yml').read_text()
        self.assertLess(workflow.index('scripts/validate-release-assets.py dist'),
                        workflow.index('gh release create'))
        self.assertNotIn('dist/heliox-*.dmg', workflow)
        for arch in ('arm64', 'x86_64'):
            for suffix in ('.dmg', '.dmg.sha256'):
                self.assertIn(f'dist/heliox-{arch}{suffix}', workflow)


if __name__ == '__main__':
    unittest.main()
