#!/usr/bin/env python3
"""4x picture upscaling with Real-ESRGAN weights (RealESRGAN_x4plus.pth or realesr-general-x4v3.pth) in plain PyTorch."""
import os
from pathlib import Path

import numpy as np
import torch
from torch import nn
from torch.nn import functional as F


THREADS = int(os.environ.get("AI_UPSCALE_THREADS", "6"))


class Dense(nn.Module):
    def __init__(self, nf=64, gc=32):
        super().__init__()
        for k in range(1, 6):
            setattr(self, f"conv{k}", nn.Conv2d(nf + (k - 1) * gc, gc if k < 5 else nf, 3, 1, 1))

    def forward(self, x):
        parts = [x]
        for k in range(1, 5):
            parts.append(F.leaky_relu(getattr(self, f"conv{k}")(torch.cat(parts, 1)), 0.2))
        return self.conv5(torch.cat(parts, 1)) * 0.2 + x


class RRDB(nn.Module):
    def __init__(self):
        super().__init__()
        self.rdb1, self.rdb2, self.rdb3 = Dense(), Dense(), Dense()

    def forward(self, x):
        return self.rdb3(self.rdb2(self.rdb1(x))) * 0.2 + x


class RRDBNet(nn.Module):
    def __init__(self, blocks=23):
        super().__init__()
        self.conv_first = nn.Conv2d(3, 64, 3, 1, 1)
        self.body = nn.Sequential(*[RRDB() for _ in range(blocks)])
        for n in ("conv_body", "conv_up1", "conv_up2", "conv_hr"):
            setattr(self, n, nn.Conv2d(64, 64, 3, 1, 1))
        self.conv_last = nn.Conv2d(64, 3, 3, 1, 1)

    def forward(self, x):
        f = self.conv_first(x)
        f = f + self.conv_body(self.body(f))
        for up in (self.conv_up1, self.conv_up2):
            f = F.leaky_relu(up(F.interpolate(f, scale_factor=2, mode="nearest")), 0.2)
        return self.conv_last(F.leaky_relu(self.conv_hr(f), 0.2))


class VGG(nn.Module):
    def __init__(self, convs=32):
        super().__init__()
        layers = [nn.Conv2d(3, 64, 3, 1, 1), nn.PReLU(64)]
        for _ in range(convs):
            layers += [nn.Conv2d(64, 64, 3, 1, 1), nn.PReLU(64)]
        self.body = nn.ModuleList(layers + [nn.Conv2d(64, 48, 3, 1, 1)])

    def forward(self, x):
        y = x
        for layer in self.body:
            y = layer(y)
        return F.pixel_shuffle(y, 4) + F.interpolate(x, scale_factor=4, mode="nearest")


def restore(a, y, scale, wrap, amount=0.8):
    """Add back the colour detail the model took for noise (asphalt, cloth, brick): what the reduced result lacks of the original."""
    h, w = a.shape[:2]
    lost = a[..., :3] - y[..., :3].reshape(h, scale, w, scale, 3).mean((1, 3))
    p = 4
    x = np.pad(lost, ((p, p), (p, p), (0, 0)), mode="wrap" if wrap else "edge").astype(np.float32)
    t = F.interpolate(torch.from_numpy(x.transpose(2, 0, 1)[None].copy()), scale_factor=scale, mode="bicubic", align_corners=False)
    y = y.copy()
    y[..., :3] = np.clip(y[..., :3] + amount * t[0].numpy().transpose(1, 2, 0)[p * scale:-p * scale, p * scale:-p * scale], 0, 1)
    return y


class Upscaler:
    PAD = 12

    def __init__(self, weights: Path):
        torch.set_num_threads(THREADS)
        d = torch.load(weights, map_location="cpu", weights_only=True)
        if "params_ema" in d:
            self.net = RRDBNet()
            self.net.load_state_dict(d["params_ema"])
        else:
            self.net = VGG()
            self.net.load_state_dict(d["params"])
        self.net.eval().to(memory_format=torch.channels_last)

    def rgb(self, a: np.ndarray, wrap: bool) -> np.ndarray:
        """HxWx3 float 0..1 -> 4H x 4W x 3."""
        p = self.PAD
        x = np.pad(a, ((p, p), (p, p), (0, 0)), mode="wrap" if wrap else "edge")
        with torch.inference_mode():
            t = torch.from_numpy(x.transpose(2, 0, 1)[None].copy()).float().to(memory_format=torch.channels_last)
            y = self.net(t).clamp(0, 1)[0].numpy().transpose(1, 2, 0)
        return y[4 * p:-4 * p, 4 * p:-4 * p]

    def rgba(self, a: np.ndarray, scale: int, wrap: bool) -> np.ndarray:
        """HxWx4 float 0..1 -> scaled HxWx4. Colour under zero alpha is kept, as the game may ignore alpha."""
        flat = lambda c: float(c.max() - c.min()) < 1 / 255
        colour = self.rgb(a[..., :3], wrap) if not flat(a[..., 0]) or not flat(a[..., 1]) or not flat(a[..., 2]) else np.kron(a[..., :3], np.ones((4, 4, 1), np.float32))
        al = a[..., 3]
        alpha = np.kron(al, np.ones((4, 4), np.float32)) if flat(al) else self.rgb(np.repeat(al[..., None], 3, 2), wrap).mean(2)
        y = np.concatenate((colour, alpha[..., None]), 2)
        if scale == 2:  # area average
            h, w = y.shape[:2]
            y = y.reshape(h // 2, 2, w // 2, 2, 4).mean((1, 3))
        return restore(a, y, scale, wrap)
