"""Server-side fog of war on map bytes: unrevealed cells never leave the server."""
from io import BytesIO

from rpg_table.errors import TableError

MAX_PIXELS = 40_000_000


def needed(fog: dict):
    return bool(fog.get('enabled') or fog.get('hidden'))


def mask(raw: bytes, grid: dict, fog: dict, cells: str | None = None):
    """Return a PNG where every hidden cell (outside the revealed rectangles, or in a hidden one) is opaque black.

    `cells`: on a map with walls, the audience's cell states (`vision.cell_states`, GM fog already applied): only
    explored and visible cells keep their pixels (MV-7, MV-27)."""
    from PIL import Image, ImageDraw
    try:
        with Image.open(BytesIO(raw)) as source:
            if source.width * source.height > MAX_PIXELS:
                raise TableError(503)
            image = source.convert('RGB')
    except (OSError, ValueError, Image.DecompressionBombError):
        raise TableError(503) from None
    if cells is not None:
        opened = bytes(255 if state != '0' else 0 for state in cells)
        keep = Image.frombytes('L', (grid['width'], grid['height']), opened).resize(image.size, Image.Resampling.NEAREST)
        result = Image.composite(image, Image.new('RGB', image.size, (0, 0, 0)), keep)
        output = BytesIO()
        result.save(output, format='PNG')
        return output.getvalue(), 'image/png'
    # The map image is stretched over the grid, so cells may be non-square in pixels.
    cell_w, cell_h = image.width / grid['width'], image.height / grid['height']
    # Without the lot 1 fog, everything is kept except the NAS always-hidden areas.
    keep = Image.new('L', image.size, 0 if fog.get('enabled', True) else 255)
    draw = ImageDraw.Draw(keep)
    def paint(rect, value):
        draw.rectangle((round(rect['x'] * cell_w), round(rect['y'] * cell_h),
            round((rect['x'] + rect['w']) * cell_w) - 1, round((rect['y'] + rect['h']) * cell_h) - 1), fill=value)
    if fog.get('enabled', True):
        for rect in fog.get('revealed', []):
            paint(rect, 255)
    for rect in fog.get('hidden', []):
        paint(rect, 0)
    result = Image.composite(image, Image.new('RGB', image.size, (0, 0, 0)), keep)
    output = BytesIO()
    result.save(output, format='PNG')
    return output.getvalue(), 'image/png'
