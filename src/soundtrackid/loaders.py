"""Video and audio loading."""

from pathlib import Path

import av
import numpy as np
from av.error import InvalidDataError
from numpy.typing import NDArray


class VideoLoader:
    def __init__(self, target_sample_rate: int = 16000, mono: bool = True) -> None:
        self.target_sample_rate = target_sample_rate
        self.mono = mono

    def load(self, path: Path) -> tuple[NDArray[np.float32], int]:
        """Extract audio from a video file using PyAV.

        A file without audio to read raises a ValueError that tells the user why.
        """
        try:
            container = av.open(str(path))
        except InvalidDataError as exc:
            raise ValueError(
                "This file can't be read. It may be damaged, or not a video or "
                "audio file."
            ) from exc

        frames = []
        with container:
            if not container.streams.audio:
                raise ValueError(
                    "This film has no audio track, so there is no music to identify."
                )
            audio_stream = container.streams.audio[0]

            # Set up resampler
            resampler = av.AudioResampler(
                format="s16",
                layout="mono" if self.mono else audio_stream.layout,
                rate=self.target_sample_rate,
            )

            for frame in container.decode(audio=0):
                resampled = resampler.resample(frame)
                for r in resampled:
                    frames.append(r.to_ndarray())

        if not frames:
            raise ValueError(
                "This film's audio track is empty, so there is no music to identify."
            )

        audio = np.concatenate(frames, axis=1).flatten()
        audio = audio.astype(np.float32) / 32768.0

        return audio, self.target_sample_rate
