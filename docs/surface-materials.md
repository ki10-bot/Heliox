# Materialdarstellung: Architektur und Regressionstest

## Ursache der verdeckten Inhalte

Heliox hängt einen `HelioxSurfaceView` unter den nativen Fensterinhalt. Dieser
Container enthält je nach Material einen Glas-/Vibrancy-View sowie Tönung,
Körnung und Lichtreflexe.

`addSubview:positioned:NSWindowBelow` allein garantiert diese Reihenfolge nicht:
Chromiums `NativeWidgetNSWindowBridge::SortSubviews()` sortiert die nativen
Subviews erneut, zum Beispiel beim Einhängen von WebContents. Der bisherige
Container war ein gewöhnlicher `NSView`. Anders als seine Material-Kinder wurde
er deshalb nicht als Hintergrund erkannt und hinter dem Compositor einsortiert,
also visuell **vor** dessen Inhalt. Tönung verdunkelte dann die Bedienelemente,
Glas konnte sie weichzeichnen und Frosted Glass sie vollständig verdecken.

Der Host kennzeichnet jetzt den **äußeren Container** mit
`kFrameMaterialBackgroundViewIdentifier`. Remote Cocoa behandelt diesen Marker
in derselben Sortierkategorie wie native Hintergrundeffekte. Die Reihenfolge ist
somit auch nach erneutem Sortieren:

1. Heliox-Materialcontainer einschließlich aller dekorativen Unteransichten
2. Views-Compositor mit Browseroberfläche
3. die entsprechend Chromium angeordneten nativen Inhaltsansichten

Der Materialcontainer bleibt für Mausereignisse transparent. Es werden weder
Fenster-Alpha noch Filter auf die Browseroberfläche oder WebContents angewendet.
Deckend benutzt weiterhin den unveränderten deckenden Helium-Zeichenpfad.
Neue Profile starten deckend; explizit gespeicherte Materialauswahlen bleiben
erhalten.

## Weitere Korrekturen

- Transparenz und Blur-Tönung akzeptieren echte 0 %. Die bisherige unsichtbare
  Untergrenze von 5 % entfällt. Der nahezu transparente NSWindow-Hintergrund
  (Alpha 0,001) als AppKit-Performance-Schutz bleibt bestehen.
- Frosted Glass zeichnet sein wiederholtes Rauschmuster in einem eigenen View.
  `CALayer.backgroundColor` unterstützt keine Musterfarben; die Umwandlung eines
  `NSColor`-Musters in einen Layer-Hintergrund war dafür ungeeignet.
- Blur bleibt ein WindowServer-Hintergrundeffekt. Beim Entfernen oder Umhängen
  des Materialcontainers wird der Radius des bisherigen Fensters zurückgesetzt.
- Liquid Glass verwendet weiterhin das native Material auf macOS 26 und den
  bestehenden Vibrancy-Fallback auf älteren Systemen. Die Unschärfe des
  Blur-Fallbacks wird durch AppKit bestimmt, wenn die private WindowServer-API
  nicht verfügbar ist.

## Automatisierte Prüfungen

```sh
python3 scripts/verify.py
python3 -m unittest discover -s tests -v
```

Die erste Prüfung wendet alle Heliox-Patches auf die festgelegte Helium-Version
an. Die zweite kompiliert und testet unter anderem den tatsächlichen
C++-Konfigurationscode gegen minimale externe PrefService-Typen: Standardwerte,
alle fünf Materialwerte, ungültige Werte, Begrenzung der Prozentwerte und
Glasvarianten.

Auf macOS mit Xcode/Command Line Tools und macOS-26-SDK zusätzlich:

```sh
HELIOX_VERIFY_TREE=build/verify/chromium \
  python3 -m unittest discover -s tests -p test_surface_materials.py -v
```

Dieser Test kompiliert die produktive Objective-C++-Materialimplementierung mit
AppKit und QuartzCore. Er verwendet den **unveränderten Sortiercode aus dem
gepatchten Chromium-Baum**, nicht eine Nachbildung des Sortierverhaltens.
Geprüft werden alle 25 gerichteten Materialwechsel in heller und dunkler
Darstellung, erneutes Anhängen einer Inhaltsansicht, Größenänderungen,
Hit-Testing und die Endpunkte der Deckkraft-/Tönungsregler. Nur externe
Chromium-Basistypen werden durch kleine Test-Header ersetzt. Der Verify-Workflow
führt diesen Test auf `macos-26` mit Apples `/usr/bin/patch` und separat mit GNU
patch aus; auf Linux wird er ausdrücklich übersprungen. Dies ersetzt keinen
vollständigen Chromium-Build und keine visuelle Abnahme.

### Patch-Kompatibilität mit dem Release-Build

Die Heliox-Serie wird in `scripts/verify.py` durch denselben
`helium-chromium/utils/patches.py`-Treiber wie im Release-Build angewendet,
zusätzlich mit `--no-fuzz`. `PATCH_BIN` wird sowohl bei der Vorbereitung der
Upstream-Patches als auch vom Heliox-Treiber berücksichtigt. Ohne Override
bleibt es beim Systemwerkzeug; GNU patch ist keine Voraussetzung für den
macOS-Release-Build.

Die Hunks für `native_widget_ns_window_bridge.h/.mm` müssen Kontext **vor und
nach** den Änderungen behalten. Nur einseitiger Kontext wird von Apples patch
als Verankerung am Datei-Anfang beziehungsweise -Ende interpretiert und schlägt
bei diesen Einfügungen mitten in der Datei fehl. GNU patch akzeptierte die
verkürzten Hunks dagegen. Deshalb prüft die CI jetzt beide Werkzeuge und ein
plattformunabhängiger Regressionstest sichert mindestens drei Kontextzeilen auf
beiden Seiten dieser Hunks ab. Leere Kontextzeilen mit ihrem führenden
Unified-Diff-Leerzeichen dürfen nicht entfernt werden.

## Visuelle Abnahme vor einer Veröffentlichung

Mit einem frisch gebauten Heliox auf einem echten Mac prüfen, idealerweise mit
einem kontrastreichen Fenster oder Hintergrundbild **hinter** dem Browser:

- Alle vier Layouts: Klassisch, Dynamisch, Kompakt und Vertikal; bei vertikalen
  Tabs zusätzlich linke/rechte und ein-/ausgeklappte Seitenleiste.
- In jedem Material müssen Einstellungen, Webseitentext, Adressleiste und Tabs
  scharf, ungedimmt und bedienbar bleiben. Nur freie Browserrahmenflächen sollen
  den Desktop durchscheinen lassen; normale Webseiten bleiben deckend.
- Transparent: Deckkraft 0/50/100 %, ohne Hintergrundunschärfe.
- Liquid Glass: Regular/Clear, Tönung und Reflexe; zusätzlich Fallback auf einem
  älteren unterstützten macOS prüfen.
- Blur: Unschärfe 0/50/100 % und Tönung 0/50/100 %; kein Weichzeichnen von Text.
- Frosted Glass: Frost, Tönung und Körnung jeweils am Minimum und Maximum;
  Körnung nur im Hintergrund, keine flächige Überdeckung der Webseite.
- Zwischen allen Materialien wechseln und zu Deckend zurückkehren: keine
  zurückbleibende Tönung, Körnung oder Unschärfe.
- Tabs öffnen/verschieben/schließen, Fenstergröße ändern, Vollbild betreten und
  verlassen, rahmenlosen Modus nutzen, Fenster inaktivieren und erneut starten.
- Gespeicherte Optionen und „Auf Standardeinstellungen zurücksetzen“ je Material
  prüfen; mehrere Fenster und Profile sowie unveränderte PWA-Fenster prüfen.

Die native Testsuite prüft die Sortier- und Zustandsregression. Den tatsächlichen
Desktop-Look, WindowServer-Effekte und das Verhalten während Animationen kann
nur diese visuelle Abnahme bestätigen.
