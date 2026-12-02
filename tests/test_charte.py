"""Charte JDR 4.0 (CDC Direction artistique, lot 0) : jetons, polices sous licence OFL, or unique dans tous les modes."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'frontend' / 'src'
PLAY = ROOT / 'rpg_table' / 'static' / 'play'
FONTS = ('cinzel-latin-wght-normal', 'spectral-latin-400-normal', 'spectral-latin-400-italic', 'spectral-latin-600-normal', 'geist-latin-wght-normal')


def tokens(css):
    return dict(re.findall(r'(--da-[\w-]+):\s*([^;}]+)', css))


def luminance(color):
    channels = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b):
    high, low = sorted((luminance(a), luminance(b)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def test_charte_tokens_follow_da_1_to_da_5():
    values = tokens((SOURCE / 'charte.css').read_text())
    assert values['--da-bg'] == '#16161a' and values['--da-text'] == '#ecebf1'
    assert values['--da-font-title'].startswith("'Cinzel'")
    assert values['--da-font-story'].startswith("'Spectral'")
    assert values['--da-font-ui'].startswith("'Geist'")
    for name in ('text', 'muted', 'gold', 'danger', 'move', 'bonus', 'reaction', 'private'):
        for surface in ('bg', 'surface'):
            assert contrast(values[f'--da-{name}'], values[f'--da-{surface}']) >= 4.5, (name, surface)
    assert contrast(values['--da-on-gold'], values['--da-gold']) >= 4.5
    assert contrast(values['--da-private'], values['--da-private-bg']) >= 4.5


def test_fonts_are_self_hosted_with_their_ofl_licence():
    css = (PLAY / 'app.css').read_text()
    assert 'fonts.googleapis' not in css and 'http' not in re.sub(r'/\*.*?\*/', '', css, flags=re.S)
    for font in FONTS:
        assert (PLAY / 'fonts' / f'{font}.woff2').stat().st_size > 10_000
        assert re.search(rf'url\("?\./fonts/{font}\.woff2"?\)', css), font
    for family in ('Cinzel', 'Spectral', 'Geist'):
        licence = (PLAY / 'fonts' / f'OFL-{family}.txt').read_text()
        assert 'SIL OPEN FONT LICENSE Version 1.1' in licence
        assert 'with Reserved Font Name' not in licence


def test_no_mode_has_its_own_colour():
    """DA-2b remplace PI-5 : narration, exploration et combat partagent l'or."""
    css = (SOURCE / 'style.css').read_text()
    assert not re.search(r'--(narration|exploration|combat)(-bg)?\s*:', css)
    assert not re.search(r'\.mode-(narration|exploration|combat)\b', css)
    assert re.search(r'--mode:\s*var\(--da-gold\)', css)
    built = (PLAY / 'app.css').read_text()
    assert 'mode-narration' not in built and '--combat-bg' not in built


def test_style_uses_the_charte_palette_only():
    """Les anciennes teintes bleu-vert (fond #0f1a1f, panneaux #172a31…) ont disparu."""
    css = (SOURCE / 'style.css').read_text()
    for old in ('#0f1a1f', '#172a31', '#132228', '#0f2026', '#112027', '#06090b', 'Georgia', 'Inter'):
        assert old not in css, old


def test_wheel_ships_the_fonts_and_their_licences():
    """Le Dockerfile installe le wheel : chaque fichier de static/play doit être couvert par package-data."""
    from fnmatch import fnmatch
    globs = re.findall(r'"(static/[^"]+)"', (ROOT / 'pyproject.toml').read_text())
    package = ROOT / 'rpg_table'
    for file in (PLAY / 'fonts').iterdir():
        relative = file.relative_to(package).as_posix()
        assert any(fnmatch(relative, pattern) for pattern in globs), relative
