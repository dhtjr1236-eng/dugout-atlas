"""Offline animation export, isolated from Qt and the live chart renderer."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import multiprocessing as mp
import os
from pathlib import Path
import tempfile
import threading
from time import sleep
from collections.abc import Callable

from PIL import GifImagePlugin, Image, ImageChops, ImageDraw, ImageFont, features
from config.theme_tokens import tokens_for, race_palette


@dataclass(frozen=True)
class AnimationOptions:
    format: str = 'GIF'
    seconds: int = 8
    fps: int = 10
    width: int = 960
    loop: bool = True

    def validate(self) -> None:
        if self.format not in ('GIF', 'WEBP') or not 6 <= self.seconds <= 12 or self.fps not in (5, 10) or self.width not in (640, 960):
            raise ValueError('Invalid animation options')
        if self.format == 'WEBP' and not features.check('webp'):
            raise ValueError('WebP is unavailable in this Pillow build')


@dataclass(frozen=True)
class RaceSnapshot:
    dates: tuple[str, ...]
    values: tuple[tuple[float | None, ...], ...]
    names: tuple[str, ...]
    metric: str
    season: int
    limits: tuple[float, float]
    dark: bool = False
    font: str = ''
    footer: str = ''
    extrema: tuple[str, ...] = ()
    accent: str = 'blue'


def render_frame(snapshot: RaceSnapshot, index: int, width: int) -> Image.Image:
    """Render only acquired samples; gaps are not filled with invented values."""
    height = width * 9 // 16
    scale = width / 960
    theme = 'dark' if snapshot.dark else 'light'
    tokens = tokens_for(theme, snapshot.accent)
    bg, fg, grid = tokens['--color-surface'], tokens['--color-text'], tokens['--color-border-strong']
    im = Image.new('RGB', (width, height), bg)
    draw = ImageDraw.Draw(im)
    def font(size):
        try:
            return ImageFont.truetype(snapshot.font, max(10, int(size * scale)))
        except OSError:
            return ImageFont.load_default(size=max(10, int(size * scale)))
    def text(x, y, value, size=18, color=fg):
        value = str(value)
        face = font(size)
        while draw.textlength(value, font=face) > width - x * scale - 16 and len(value) > 2:
            value = value[:-2] + '…'
        draw.text((int(x * scale), int(y * scale)), value, font=face, fill=color)
    text(24, 12, f'Dugout Atlas  ·  {snapshot.season}  ·  {snapshot.metric}', 24)
    text(24, 47, snapshot.dates[index], 20)
    colors = race_palette(theme, snapshot.accent)
    if snapshot.accent == 'neon':
        inset, length = 8 * scale, 20 * scale
        for x, y, dx, dy in ((inset,inset,1,1),(width-inset,inset,-1,1),
                              (inset,height-inset,1,-1),(width-inset,height-inset,-1,-1)):
            draw.line((x,y+dy*length,x,y,x+dx*length,y), fill=colors[0], width=max(1,int(2*scale)))
    for i, (name, values) in enumerate(zip(snapshot.names, snapshot.values)):
        value = values[index]
        label = '—' if value is None else f'{value:.3f}'
        text(24 + i * (455 if len(snapshot.names) == 2 else 305), 80,
             f'{name[:24] if len(snapshot.names) == 2 else name[:16]}   {label}', 22, colors[i])
        if i < len(snapshot.extrema):
            text(24 + i * (455 if len(snapshot.names) == 2 else 305), 112, snapshot.extrema[i], 14, colors[i])
    left, top, right, bottom = (int(v * scale) for v in (76, 156, 922, 439))
    low, high = snapshot.limits
    def xy(j, value):
        return left + (right-left)*j/max(1,len(snapshot.dates)-1), bottom-(bottom-top)*(value-low)/(high-low)
    for k in range(5):
        value = low + (high-low)*k/4
        y = xy(0, value)[1]
        draw.line((left,y,right,y), fill=grid)
        text(9, y/scale-9, f'{value:.3f}', 14)
    # Separate plot layer provides true clipping when a manual axis excludes values.
    with closing(Image.new('RGB', (right-left+1, bottom-top+1), bg)) as layer:
        painter = ImageDraw.Draw(layer)
        for k in range(5):
            y = (bottom-top)*k/4
            painter.line((0,y,right-left,y), fill=grid)
        for i, values in enumerate(snapshot.values):
            previous = None
            for j, value in enumerate(values[:index+1]):
                if value is None:
                    previous = None
                    continue
                x,y = xy(j,value); point=(x-left,y-top)
                if previous is not None:
                    if snapshot.accent == 'neon' and snapshot.dark:
                        rgb = tuple(int(colors[i][k:k+2], 16) for k in (1,3,5))
                        background = tuple(int(bg[k:k+2],16) for k in (1,3,5))
                        halo = tuple(round(a*.18+b*.82) for a,b in zip(rgb,background))
                        painter.line((*previous,*point), fill=halo, width=max(4,int(9*scale)))
                    painter.line((*previous,*point), fill=colors[i], width=max(2,int(3*scale)))
                previous=point
            value=values[index]
            if value is not None:
                x,y=xy(index,value); x-=left; y-=top
                if low <= value <= high:
                    r=6*scale
                    painter.ellipse((x-r,y-r,x+r,y+r),fill=colors[i])
                else:
                    y=0 if value>high else bottom-top
                    direction=1 if value>high else -1
                    painter.polygon([(x,y),(x-7,y+direction*12),(x+7,y+direction*12)],fill=colors[i])
        im.paste(layer,(left,top))
    text(76,448,snapshot.dates[0],14)
    text(810,448,snapshot.dates[-1],14)
    text(24,480,snapshot.footer,15)
    text(24,506,'OPS = OBP + SLG' if snapshot.metric=='OPS' else 'FanGraphs range samples',14)
    return im


def _gif_delta_tile(frame: Image.Image, delta: Image.Image, box):
    """Crop a color-correct tile and omit unchanged pixels when a palette slot is free."""
    tile = frame.crop(box)
    with delta.crop(box) as area:
        red, green, blue = area.split()
    try:
        with ImageChops.lighter(red, green) as rg, ImageChops.lighter(rg, blue) as maximum:
            changed = maximum.point([0] + [255] * 255)
    finally:
        red.close()
        green.close()
        blue.close()
    with changed:
        # Colors used only on unchanged pixels may also serve as the transparent index.
        hist = tile.histogram(mask=changed)
        palette = tile.getpalette()
        count = len(palette) // 3
        clear = next((i for i in range(count) if not hist[i]), None)
        if clear is None and count < 256:
            clear = count
            tile.putpalette(palette + [0, 0, 0])
        if clear is not None:
            with ImageChops.invert(changed) as unchanged:
                tile.paste(clear, mask=unchanged)
            return tile, {'transparency': clear}
    return tile, {}


def _write_gif(snapshot: RaceSnapshot, options: AnimationOptions, path: str, connection, stop=None) -> None:
    """Stream opaque chart frames, retaining one pending tile for duplicate delays.

    Pillow's save_all buffers the whole animation even with a frame generator.
    Its GIF block helpers accept paletted frames; each changed tile gets its own
    palette so antialiasing and theme colors match the full-frame render.
    """
    total = options.seconds * options.fps
    step = 1000 // options.fps
    last_index = None
    previous_rgb = pending = None
    delay = 0
    offset = (0, 0)
    first = True
    params = {}
    try:
        with open(path, 'wb') as output:
            for frame in range(total):
                if stop is not None and stop():
                    return
                index = round(frame * (len(snapshot.dates) - 1) / (total - 1))
                if index != last_index:
                    with render_frame(snapshot, index, options.width) as image:
                        indexed = image.convert('P', palette=Image.Palette.ADAPTIVE)
                    with indexed:
                        current_rgb = indexed.convert('RGB')
                        if previous_rgb is None:
                            box = (0, 0, *indexed.size)
                            next_tile, next_params = indexed.copy(), {}
                            header = {'duration': step}
                            if options.loop:
                                header['loop'] = 0
                            output.writelines(GifImagePlugin.getheader(indexed, info=header)[0])
                        else:
                            with ImageChops.difference(previous_rgb, current_rgb) as delta:
                                box = delta.getbbox()
                                if box:
                                    next_tile, next_params = _gif_delta_tile(indexed, delta, box)
                            previous_rgb.close()
                        previous_rgb = current_rgb
                        if box:
                            if pending is not None:
                                output.writelines(GifImagePlugin.getdata(
                                    pending, offset, duration=delay, include_color_table=not first, **params))
                                pending.close()
                                first = False
                            pending, params = next_tile, next_params
                            offset = box[:2]
                            delay = 0
                    last_index = index
                delay += step
                connection.send(('render', frame + 1, total))
            connection.send(('encode', total, total))
            output.writelines(GifImagePlugin.getdata(
                pending, offset, duration=delay, include_color_table=not first, **params))
            output.write(b';')  # GIF trailer
    finally:
        if pending is not None:
            pending.close()
        if previous_rgb is not None:
            previous_rgb.close()


def _write_webp(snapshot: RaceSnapshot, options: AnimationOptions, path: str, connection, stop=None) -> None:
    """Give Pillow one lazy multiframe source, not a list of raw images.

    Pillow 13 materializes append_images even if it is a generator, but seeks
    multiframe sources on demand. Keep only the first and current RGB image.
    """
    total = options.seconds * options.fps

    class RemainingFrames:
        mode = "RGB"
        n_frames = total - 1
        image: Image.Image | None = None

        def close(self):
            if self.image is not None:
                self.image.close()
                self.image = None

        def seek(self, frame):
            self.close()
            if stop is not None and stop():
                raise InterruptedError("WebP export cancelled")
            index = round((frame + 1) * (len(snapshot.dates) - 1) / (total - 1))
            self.image = render_frame(snapshot, index, options.width)
            connection.send(("render", frame + 2, total))
            if frame + 2 == total:
                connection.send(("encode", total, total))

        def getim(self):
            return self.image.getim()

    with closing(render_frame(snapshot, 0, options.width)) as first, closing(RemainingFrames()) as rest:
        connection.send(("render", 1, total))
        first.save(path, format="WEBP", save_all=True, append_images=[rest],
                   duration=1000 // options.fps, loop=0 if options.loop else 1,
                   lossless=True, method=3)


def _encode(snapshot: RaceSnapshot, options: AnimationOptions, path: str, connection) -> None:
    """Child process: cancellation can terminate even a busy image encoder."""
    total = options.seconds * options.fps
    stop = connection.poll  # The reverse channel carries only a cancellation request.
    try:
        if options.format == 'GIF':
            _write_gif(snapshot, options, path, connection, stop)
        else:
            _write_webp(snapshot, options, path, connection, stop)
        if not stop():
            connection.send(('done', total, total))
    except Exception as exc:
        if not stop():
            connection.send(('error', type(exc).__name__, 0))
    finally:
        connection.close()


def export_animation(snapshot: RaceSnapshot, options: AnimationOptions, destination: Path,
                     cancel: threading.Event, progress: Callable = lambda value: None) -> bool:
    """Publish atomically on success; preserve existing files on cancel/failure."""
    options.validate()
    if not snapshot.dates or len(snapshot.names) not in (2, 3) or len(snapshot.values) != len(snapshot.names):
        raise ValueError('Two or three loaded players and dates are required')
    if any(len(values)!=len(snapshot.dates) for values in snapshot.values) or not snapshot.limits[0]<snapshot.limits[1]:
        raise ValueError('Invalid race snapshot')
    if cancel.is_set():
        return False
    destination=Path(destination)
    destination.parent.mkdir(parents=True,exist_ok=True)
    handle, temporary=tempfile.mkstemp(prefix='.race-',suffix='.tmp',dir=destination.parent)
    os.close(handle)
    context=mp.get_context('spawn')
    receiver,sender=context.Pipe(duplex=True)
    process=context.Process(target=_encode,args=(snapshot,options,temporary,sender),daemon=True)
    started=False
    success=False
    try:
        process.start(); started=True; sender.close()
        while True:
            if cancel.is_set():
                return False
            if receiver.poll(.05):
                try:
                    message=receiver.recv()
                except EOFError:
                    break
                if message[0]=='error':
                    raise RuntimeError('Animation encoding failed: '+message[1])
                if message[0]=='done':
                    success=True
                    break
                progress(message)
            elif not process.is_alive():
                break
        if not success:
            raise RuntimeError('Animation encoder stopped unexpectedly')
        if cancel.is_set():
            return False
        os.replace(temporary,destination)
        return True
    finally:
        if started:
            # Let the encoder unwind and release its file before terminating a
            # stuck native codec. Windows may briefly keep a sharing lock after exit.
            if not success and process.is_alive():
                try:
                    receiver.send_bytes(b"cancel")
                except (EOFError, OSError):
                    pass  # Child closed its end between is_alive() and send.
            process.join(timeout=0.75)
            if process.is_alive():
                process.terminate()
                process.join()
            process.close()
        receiver.close(); sender.close()
        for attempt in range(6):
            try:
                Path(temporary).unlink(missing_ok=True)
                break
            except PermissionError as exc:
                if getattr(exc, "winerror", None) != 32 or attempt == 5:
                    raise
                sleep(0.025 * (2 ** attempt))
