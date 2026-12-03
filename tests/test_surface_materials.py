"""Material regressions; native tests use the real AppKit implementation on macOS.

Run scripts/verify.py first, then set HELIOX_VERIFY_TREE=build/verify/chromium
for tests against the applied upstream source (including Chromium's sorter).
No Chromium build is needed: only external dependency headers are stubbed.
"""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
MATERIALS = ROOT / 'patches/heliox/surface-materials.patch'
PREFIX = 'chrome/browser/ui/views/helium/'


def added_file(name):
    patch = MATERIALS.read_text()
    section = patch.split('+++ b/' + PREFIX + name + '\n', 1)[1]
    section = section.split('\n--- ', 1)[0]
    return '\n'.join(line[1:] for line in section.splitlines()
                     if line.startswith('+')) + '\n'


def function(text, signature):
    """Extract an unmodified upstream function, including its complete body."""
    start = text.index(signature)
    brace = text.index('{', start)
    depth = 1
    end = brace + 1
    while depth:
        depth += (text[end] == '{') - (text[end] == '}')
        end += 1
    return text[start:end]


class SurfaceMaterialTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.tree = Path(self.temp.name)
        for name in ('heliox_surface.h', 'heliox_surface.cc',
                     'heliox_surface_view_mac.h', 'heliox_surface_view_mac.mm'):
            self.put(PREFIX + name, added_file(name))
        # Minimal external types only; all material and preference logic is real.
        prefs = (ROOT / 'patches/heliox/surface-prefs.patch').read_text()
        declarations = '\n'.join(line[1:] for line in prefs.splitlines()
                                 if line.startswith('+') and not line.startswith('+++'))
        names = re.findall(r'inline constexpr char (kHeliox\w+)\[\]\s*=\s*("[^"]+");',
                           declarations)
        self.assertEqual(len(names), 10)
        self.put('chrome/common/pref_names.h', '#pragma once\nnamespace prefs {\n' +
                 '\n'.join(f'inline constexpr char {n}[] = {v};' for n, v in names) + '\n}\n')
        self.put('components/prefs/pref_service.h', '''#pragma once
#include <map>
#include <string>
class PrefService {
 public:
  int GetInteger(const char* name) const { return values.at(name); }
  std::map<std::string, int> values;
};
''')

    def put(self, path, content):
        dest = self.tree / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content)

    def compile_run(self, sources, flags=()):
        compiler = shutil.which('clang++' if sys.platform == 'darwin' else 'c++')
        if not compiler:
            self.skipTest('C++ compiler not available')
        binary = self.tree / 'test'
        command = [compiler, '-std=c++20', '-Wall', '-Wextra', '-Werror',
                   '-I', str(self.tree), *map(str, sources), *flags, '-o', str(binary)]
        result = subprocess.run(command, text=True, capture_output=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = subprocess.run([str(binary)], text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_config_defaults_validation_and_all_materials(self):
        prefs = (ROOT / 'patches/heliox/surface-prefs.patch').read_text()
        defaults = re.findall(r'RegisterIntegerPref\(prefs::(kHeliox\w+), (\d+)\)', prefs)
        self.assertEqual(len(defaults), 10)
        initializers = '\n'.join(f'p.values[prefs::{name}] = {value};'
                                 for name, value in defaults)
        self.put('config_test.cc', '''#include <algorithm>
#include <cassert>
#include "chrome/browser/ui/views/helium/heliox_surface.h"
#include "chrome/common/pref_names.h"
#include "components/prefs/pref_service.h"
int main() {
  using namespace heliox;
  assert(GetSurfaceStyle(nullptr) == SurfaceStyle::kSolid);
  assert(GetSurfaceConfig(nullptr) == SurfaceConfig{});
  PrefService p;
''' + initializers + '''
  assert(GetSurfaceStyle(&p) == SurfaceStyle::kSolid);
  assert(GetSurfaceOptionPrefNames().size() == 9);
  for (int style = -2; style <= 6; ++style) {
    p.values[GetSurfaceStylePrefName()] = style;
    const auto expected = style >= 0 && style <= 4
        ? static_cast<SurfaceStyle>(style) : SurfaceStyle::kSolid;
    assert(GetSurfaceStyle(&p) == expected);
    assert(GetSurfaceConfig(&p).style == expected);
  }
  for (const char* option : GetSurfaceOptionPrefNames()) {
    for (int value : {-100, 0, 50, 100, 200}) {
      p.values[option] = value;
      const auto c = GetSurfaceConfig(&p);
      struct PercentField { const char* name; int SurfaceConfig::*field; };
      for (const auto& f : {
          PercentField{prefs::kHelioxTransparentOpacity, &SurfaceConfig::transparent_opacity},
          PercentField{prefs::kHelioxLiquidGlassTint, &SurfaceConfig::glass_tint},
          PercentField{prefs::kHelioxLiquidGlassHighlight, &SurfaceConfig::glass_highlight},
          PercentField{prefs::kHelioxBlurRadius, &SurfaceConfig::blur_radius},
          PercentField{prefs::kHelioxBlurTint, &SurfaceConfig::blur_tint},
          PercentField{prefs::kHelioxFrostedGlassFrost, &SurfaceConfig::frost},
          PercentField{prefs::kHelioxFrostedGlassTint, &SurfaceConfig::frost_tint},
          PercentField{prefs::kHelioxFrostedGlassGrain, &SurfaceConfig::frost_grain}}) {
        assert(c.*(f.field) == std::clamp(p.GetInteger(f.name), 0, 100));
      }
    }
  }
  for (int value : {-1, 0, 1, 2}) {
    p.values[prefs::kHelioxLiquidGlassVariant] = value;
    assert(GetSurfaceConfig(&p).glass_variant ==
           (value == 1 ? GlassVariant::kClear : GlassVariant::kRegular));
  }
}
''')
        self.compile_run([self.tree / 'config_test.cc', self.tree / PREFIX / 'heliox_surface.cc'])

    def test_container_is_registered_with_the_native_sorter(self):
        patch = MATERIALS.read_text()
        self.assertIn('background_view_.identifier =\n+        '
                      'remote_cocoa::kFrameMaterialBackgroundViewIdentifier;', patch)
        self.assertIn('isEqualToString:remote_cocoa::kFrameMaterialBackgroundViewIdentifier]', patch)
        self.assertIn('kFrameMaterialBackgroundViewIdentifier;', patch)

    def test_opacity_endpoints_and_grain_are_not_flattened(self):
        source = added_file('heliox_surface_view_mac.mm')
        self.assertNotIn('std::max<CGFloat>', source)
        self.assertIn('NSRectFillUsingOperation(dirtyRect, NSCompositingOperationSourceOver)', source)
        self.assertNotIn('[NSColor colorWithPatternImage:HelioxGrainImage()].CGColor', source)
        self.assertIn('HelioxSetWindowBlur(self.window, 0.0)', source)

    @unittest.skipUnless(sys.platform == 'darwin' and os.environ.get('HELIOX_VERIFY_TREE'),
                         'needs macOS and the verified upstream tree')
    def test_native_material_transitions_and_chromium_sorting(self):
        upstream = Path(os.environ['HELIOX_VERIFY_TREE'])
        for name in ('heliox_surface.h', 'heliox_surface_view_mac.h',
                     'heliox_surface_view_mac.mm'):
            applied = (upstream / PREFIX / name).read_text()
            self.assertEqual(applied, added_file(name))
            self.put(PREFIX + name, applied)
        bridge = (upstream / 'components/remote_cocoa/app_shim/native_widget_ns_window_bridge.mm').read_text()
        widget = (upstream / 'chrome/browser/ui/views/frame/browser_native_widget_mac.mm').read_text()
        marker = re.search(r'background_view_\.identifier\s*=\s*[^;]+;', widget)[0]
        self.put('sorter.inc', '''#include <cassert>
#include <map>
#include <cstdint>
#define DCHECK_NE(a, b) assert((a) != (b))
namespace remote_cocoa {
''' + '\n'.join(re.findall(r'NSString\* const k\w*BackgroundViewIdentifier\s*=\s*@"[^"]+";', bridge)) + '''
}
@interface ViewsCompositorSuperview : NSView
@end
@implementation ViewsCompositorSuperview
@end
using RankMap = std::map<NSView*, uint64_t>;
''' + function(bridge, 'bool IsBackgroundEffectView(') + '\n' +
                 function(bridge, 'NSComparisonResult SubviewSorter(') + '''
void MarkSurface(NSView* background_view_) {
''' + marker + '\n}\n')
        self.put('base/apple/foundation_util.h', '''#pragma once
namespace base::apple {
template <typename T> T* ObjCCast(id value) {
  return [value isKindOfClass:[T class]] ? static_cast<T*>(value) : nil;
}
}
''')
        self.put('base/compiler_specific.h', '#pragma once\n#define UNSAFE_BUFFERS(...) __VA_ARGS__\n')
        self.put('base/containers/span.h', '#pragma once\n#include <span>\nnamespace base { using std::span; }\n')
        self.put('third_party/skia/include/core/SkColor.h', '''#pragma once
#include <cstdint>
using SkColor = uint32_t;
constexpr int SkColorGetR(SkColor c) { return (c >> 16) & 255; }
constexpr int SkColorGetG(SkColor c) { return (c >> 8) & 255; }
constexpr int SkColorGetB(SkColor c) { return c & 255; }
''')
        self.compile_run([ROOT / 'tests/native/surface_materials_test.mm',
                          self.tree / PREFIX / 'heliox_surface_view_mac.mm'],
                         ['-fobjc-arc', '-framework', 'Cocoa', '-framework', 'QuartzCore'])


if __name__ == '__main__':
    unittest.main()
