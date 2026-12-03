// Native smoke/regression test. Compiled by test_surface_materials.py against
// the production material implementation and Chromium's unmodified sorter.
#import <Cocoa/Cocoa.h>
#import <QuartzCore/QuartzCore.h>

#include <cassert>
#include <cmath>

#include "chrome/browser/ui/views/helium/heliox_surface_view_mac.h"
#include "sorter.inc"

namespace {

void CheckTint(NSView* surface, CGFloat expected) {
  NSView* tint = [surface valueForKey:@"tintView"];
  assert(tint);
  assert(tint.hidden == (expected == 0.0));
  if (!tint.hidden) {
    assert(std::abs(CGColorGetAlpha(tint.layer.backgroundColor) - expected) < 0.001);
  }
}

void CheckOrder(NSView* root, NSView* surface, NSView* compositor,
                NSView* web_contents) {
  RankMap rank;
  rank[web_contents] = 1;
  // This is Chromium's actual comparator, not a model of the desired order.
  [root sortSubviewsUsingFunction:&SubviewSorter context:&rank];
  assert([root.subviews indexOfObject:surface] <
         [root.subviews indexOfObject:compositor]);
  assert([root.subviews indexOfObject:compositor] <
         [root.subviews indexOfObject:web_contents]);
}

}  // namespace

int main() {
  @autoreleasepool {
    [NSApplication sharedApplication];
    const NSRect bounds = NSMakeRect(0, 0, 640, 480);
    NSWindow* window = [[NSWindow alloc]
        initWithContentRect:bounds
                  styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskResizable
                    backing:NSBackingStoreBuffered
                      defer:NO];
    window.releasedWhenClosed = NO;
    NSView* root = window.contentView;
    NSView* compositor = [[ViewsCompositorSuperview alloc] initWithFrame:bounds];
    NSView* web_contents = [[NSView alloc] initWithFrame:bounds];
    [root addSubview:compositor];
    [root addSubview:web_contents];

    for (bool dark : {false, true}) {
      // Exercise every ordered pair, including leaving/entering solid mode.
      for (int from = 0; from <= 4; ++from) {
        for (int to = 0; to <= 4; ++to) {
          NSView* surface = heliox::CreateSurfaceView(bounds);
          MarkSurface(surface);
          [root addSubview:surface positioned:NSWindowBelow relativeTo:nil];
          for (int style : {from, to}) {
            heliox::SurfaceConfig config;
            config.style = static_cast<heliox::SurfaceStyle>(style);
            config.glass_highlight = 30;
            config.frost = 45;
            config.frost_grain = 30;
            config.blur_radius = 50;
            heliox::UpdateSurfaceView(surface, config, dark, 0xff30343a);
            CheckOrder(root, surface, compositor, web_contents);
            assert([surface hitTest:NSMakePoint(20, 20)] == nil);
            NSView* grain = [surface valueForKey:@"grainView"];
            NSView* sheen = [surface valueForKey:@"sheenView"];
            NSView* frost = [surface valueForKey:@"frostView"];
            assert(grain.hidden == (style != 4));
            assert(frost.hidden == (style != 4));
            assert(sheen.hidden == (style != 2));
            // A native view attachment must not lift the material over content.
            [web_contents removeFromSuperview];
            [root addSubview:web_contents];
            CheckOrder(root, surface, compositor, web_contents);
            if (style == 0) {
              CheckTint(surface, 1.0);
            } else if (style == 1 || style == 3) {
              for (int percent : {0, 50, 100}) {
                config.transparent_opacity = percent;
                config.blur_tint = percent;
                heliox::UpdateSurfaceView(surface, config, dark, 0xff30343a);
                CheckTint(surface, percent / 100.0);
              }
            }
            [root setFrameSize:NSMakeSize(800, 600)];
            assert(NSEqualSizes(surface.frame.size, root.bounds.size));
            [root setFrameSize:bounds.size];
          }
          // Mirrors host teardown when selecting Solid or closing the window;
          // viewWillMoveToWindow must also clear any WindowServer blur.
          [surface removeFromSuperview];
          assert(surface.window == nil);
        }
      }
    }
    [window close];
  }
}
