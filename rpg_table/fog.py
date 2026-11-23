"""Server-side fog of war on map bytes: unrevealed cells never leave the server."""
from io import BytesIO

from rpg_table.errors import TableError

MAX_PIXELS = 40_000_000


def mask(raw: bytes, grid: dict, fog: dict):
    """Return a PNG where every cell outside the revealed rectangles is opaque black."""
    from PIL import Image, ImageDraw
    try:
        with Image.open(BytesIO(raw)) as source:
            if source.width * source.height > MAX_PIXELS:
                raise TableError(503)
            image = source.convert('RGB')
    except (OSError, ValueError, Image.DecompressionBombError):
        raise TableError(503) from None
    # The map image is stretched over the grid, so cells may be non-square in pixels.
    cell_w, cell_h = image.width / grid['width'], image.height / grid['height']
    keep = Image.new('L', image.size, 0)
    draw = ImageDraw.Draw(keep)
    for rect in fog.get('revealed', []):
        draw.rectangle((round(rect['x'] * cell_w), round(rect['y'] * cell_h),
            round((rect['x'] + rect['w']) * cell_w) - 1, round((rect['y'] + rect['h']) * cell_h) - 1), fill=255)
    result = Image.composite(image, Image.new('RGB', image.size, (0, 0, 0)), keep)
    output = BytesIO()
    result.save(output, format='PNG')
    return output.getvalue(), 'image/png'
