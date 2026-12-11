"""DA-13: compare streaming GIF playback to the former Pillow save_all path."""
from __future__ import annotations

from dataclasses import replace
from threading import Event

from PIL import Image, ImageChops
import pytest

from services.race_animation import AnimationOptions, RaceSnapshot, export_animation, render_frame


def _snapshot():
    return RaceSnapshot(
        ('2026-04-01', '2026-04-02', '2026-04-03'),
        ((.0, None, 1.45), (None, .9, .95), (1.1, .71, .81)),
        ('Player A', 'Player B', 'Player C'), 'OPS', 2026, (.7, 1.2),
        dark=True, accent='neon', footer='Loaded samples only',
        extrema=('High 1.450', '', 'Low .710'),
    )


def _legacy_reference(path, snap, opts):
    total = opts.seconds * opts.fps
    frames = [render_frame(snap, round(i * (len(snap.dates)-1)/(total-1)), opts.width)
              for i in range(total)]
    try:
        kwargs = {'loop': 0} if opts.loop else {}
        frames[0].save(path, format='GIF', save_all=True, append_images=frames[1:],
                       duration=1000 // opts.fps, **kwargs)
    finally:
        for frame in frames:
            frame.close()


@pytest.mark.parametrize('case,loop', [('three_dates', False), ('one_date', True),
                                       ('distinct_indices_same_pixels', False)])
def test_stream_preserves_reference_pixels_timing_loop(tmp_path, case, loop):
    snap = _snapshot()
    if case == 'one_date':
        snap = replace(snap, dates=snap.dates[:1], values=tuple(seq[:1] for seq in snap.values))
    elif case == 'distinct_indices_same_pixels':
        snap = replace(snap, dates=('Same date',) * 3, values=((None,) * 3,) * 3)
    opts = AnimationOptions(seconds=6, fps=5, width=640, loop=loop)
    reference, output = tmp_path/'reference.gif', tmp_path/'stream.gif'
    _legacy_reference(reference, snap, opts)
    output.write_bytes(b'old version')
    progress_saw_old = []
    def inspect_before_publish(message):
        if message[0] == 'encode':
            progress_saw_old.append(output.read_bytes() == b'old version')
    assert export_animation(snap, opts, output, Event(), inspect_before_publish)
    assert progress_saw_old == [True] and not list(tmp_path.glob('.race-*'))
    with Image.open(reference) as old, Image.open(output) as new:
        assert new.size == old.size == (640, 360)
        assert new.n_frames == old.n_frames == (3 if case == 'three_dates' else 1)
        assert new.info.get('loop') == old.info.get('loop') == (0 if loop else None)
        ms = 0
        for index in range(new.n_frames):
            old.seek(index)
            new.seek(index)
            assert new.info['duration'] == old.info['duration']
            ms += new.info['duration']
            with old.convert('RGB') as a, new.convert('RGB') as b:
                with ImageChops.difference(a, b) as diff:
                    assert diff.getbbox() is None
        assert ms == 6000


def test_failure_during_stream_preserves_previous_export(tmp_path):
    snap = _snapshot()
    # First date renders normally. A bad later value causes the child to fail.
    corrupt = replace(snap, values=((.0, 'invalid', 1.45), *snap.values[1:]))
    out = tmp_path/'race.gif'
    out.write_bytes(b'previous valid file')
    with pytest.raises(RuntimeError, match='Animation encoding failed'):
        export_animation(corrupt, AnimationOptions(seconds=6, fps=5, width=640), out, Event())
    assert out.read_bytes() == b'previous valid file'
    assert not list(tmp_path.glob('.race-*'))


def test_webp_once_remains_lossless(tmp_path):
    from PIL import features
    if not features.check('webp'):
        pytest.skip('WebP unavailable')
    snap = _snapshot()
    output = tmp_path/'race.webp'
    opts = AnimationOptions(format='WEBP', seconds=6, fps=5, width=640, loop=False)
    assert export_animation(snap, opts, output, Event())
    with Image.open(output) as anim:
        assert anim.n_frames == 3 and anim.info['loop'] == 1
        ms = 0
        for index in range(3):
            anim.seek(index)
            with anim.convert('RGB') as shown, render_frame(snap, index, opts.width) as source:
                with ImageChops.difference(source, shown) as diff:
                    assert diff.getbbox() is None
            ms += anim.info['duration']
        assert ms == 6000
