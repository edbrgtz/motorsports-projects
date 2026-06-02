"""Live driving simulator (Milestone 10).

A pygame window where you drive the calibrated F1 car around Monza
(or any track loaded from data/reference_lap.csv) using the keyboard.

Controls:
  W / Up arrow       throttle
  S / Down arrow     brake
  A / Left arrow     steer left
  D / Right arrow    steer right
  R                  reset to start
  T                  toggle telemetry recording
  TAB                show / hide telemetry overlay
  ESC                quit

HUD:
  - Speed (km/h), gear, RPM, throttle/brake bars
  - Lap time (live), best lap
  - On-track / off-track indicator
  - Mini-map with the car as a dot on the track

A complete lap is detected when the car crosses the start line moving
forward. On crossing, the lap time is recorded and (optionally) the lap's
telemetry is saved to data/live_lap_<timestamp>.csv.
"""

from __future__ import annotations
import math
import sys
import time
from pathlib import Path
import numpy as np
import pandas as pd

import pygame

from main import f1_2024
from realtime import RealTimeCar, CarState, nearest_segment_distance, is_on_track
from telemetry import Telemetry


ROOT = Path(__file__).parent
REF_CSV = ROOT / "data" / "reference_lap.csv"
DATA = ROOT / "data"

# Window
W, H = 1280, 800
FPS = 60
DT  = 1.0 / FPS

# Colors
BG          = (10, 10, 12)
TRACK_COL   = (70, 70, 78)
TRACK_EDGE  = (180, 180, 190)
CAR_COL     = (220, 30, 30)
HUD_BG      = (0, 0, 0, 180)
TXT         = (235, 235, 240)
GREEN       = (40, 200, 80)
RED         = (220, 40, 40)
YELLOW      = (255, 200, 30)
GREY        = (140, 140, 150)

TRACK_WIDTH_M = 12.0  # half-width = 6m


# ---------- helpers ----------

def load_track():
    if not REF_CSV.exists():
        raise SystemExit(
            "data/reference_lap.csv not found — run fastf1_loader.py first."
        )
    df = pd.read_csv(REF_CSV)
    return df["x_m"].to_numpy(), df["y_m"].to_numpy()


def car_polygon(x: float, y: float, heading: float,
                length: float = 5.0, width: float = 2.0):
    """Triangle pointing forward."""
    c, s = math.cos(heading), math.sin(heading)
    pts = [
        ( length * 0.7,  0.0),       # nose
        (-length * 0.3,  width * 0.5),
        (-length * 0.3, -width * 0.5),
    ]
    return [(x + c * px - s * py, y + s * px + c * py) for px, py in pts]


class WorldToScreen:
    """Camera that follows the car."""
    def __init__(self, w_px: int, h_px: int, zoom_pixels_per_m: float = 6.0):
        self.w_px, self.h_px = w_px, h_px
        self.zoom = zoom_pixels_per_m  # pixels per meter
        self.cx_m = 0.0
        self.cy_m = 0.0

    def update(self, target_x: float, target_y: float, lerp: float = 0.10):
        self.cx_m += (target_x - self.cx_m) * lerp
        self.cy_m += (target_y - self.cy_m) * lerp

    def w2s(self, x: float, y: float) -> tuple[int, int]:
        sx = self.w_px / 2 + (x - self.cx_m) * self.zoom
        sy = self.h_px / 2 - (y - self.cy_m) * self.zoom  # invert y (screen down)
        return int(sx), int(sy)


class Minimap:
    def __init__(self, track_x, track_y, w_px: int = 220, h_px: int = 220,
                 margin: int = 14):
        self.tx, self.ty = track_x, track_y
        self.w_px, self.h_px = w_px, h_px
        self.margin = margin
        # Precompute extents
        self.xmin, self.xmax = float(track_x.min()), float(track_x.max())
        self.ymin, self.ymax = float(track_y.min()), float(track_y.max())
        sx = (w_px - 2 * margin) / (self.xmax - self.xmin)
        sy = (h_px - 2 * margin) / (self.ymax - self.ymin)
        self.s = min(sx, sy)

    def project(self, x: float, y: float) -> tuple[int, int]:
        px = self.margin + (x - self.xmin) * self.s
        py = self.h_px - self.margin - (y - self.ymin) * self.s
        return int(px), int(py)

    def draw(self, surface: pygame.Surface, ox: int, oy: int,
             car_x: float, car_y: float):
        rect = pygame.Rect(ox, oy, self.w_px, self.h_px)
        pygame.draw.rect(surface, (0, 0, 0), rect)
        pygame.draw.rect(surface, GREY, rect, 1)
        pts = [
            (ox + self.project(self.tx[i], self.ty[i])[0],
             oy + self.project(self.tx[i], self.ty[i])[1])
            for i in range(0, len(self.tx), 4)
        ]
        if len(pts) > 1:
            pygame.draw.lines(surface, TRACK_EDGE, True, pts, 2)
        cx_px, cy_px = self.project(car_x, car_y)
        pygame.draw.circle(surface, CAR_COL, (ox + cx_px, oy + cy_px), 4)


# ---------- main loop ----------

def main() -> None:
    pygame.init()
    pygame.display.set_caption("Lap Time Simulator — Live")
    screen = pygame.display.set_mode((W, H))
    font_l = pygame.font.SysFont("Menlo,monospace", 22, bold=True)
    font_m = pygame.font.SysFont("Menlo,monospace", 16)
    font_s = pygame.font.SysFont("Menlo,monospace", 13)
    clock = pygame.time.Clock()

    track_x, track_y = load_track()
    vehicle = f1_2024()
    # Spawn at the start of the reference line, facing along the first segment
    heading0 = math.atan2(track_y[1] - track_y[0], track_x[1] - track_x[0])
    car = RealTimeCar(vehicle)
    car.reset(x=track_x[0], y=track_y[0], heading=heading0, v=0.0)

    cam = WorldToScreen(W, H, zoom_pixels_per_m=5.0)
    minimap = Minimap(track_x, track_y)

    # Lap timing
    lap_start_t = time.time()
    best_lap = float("inf")
    last_lap = None
    last_segment_seen = 0  # tracks position around the lap, for crossing detect
    n_track = len(track_x)

    # Telemetry recording
    recording = True
    rec_times, rec_speeds, rec_thr, rec_brk, rec_gears, rec_rpm = (
        [], [], [], [], [], [])
    rec_x, rec_y = [], []

    show_overlay = True
    running = True

    while running:
        # ---- input ----
        throttle = brake = 0.0
        steering = 0.0
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    running = False
                elif event.key == pygame.K_r:
                    car.reset(x=track_x[0], y=track_y[0], heading=heading0, v=0.0)
                    lap_start_t = time.time()
                    last_segment_seen = 0
                    rec_times.clear(); rec_speeds.clear(); rec_thr.clear()
                    rec_brk.clear(); rec_gears.clear(); rec_rpm.clear()
                    rec_x.clear(); rec_y.clear()
                elif event.key == pygame.K_t:
                    recording = not recording
                elif event.key == pygame.K_TAB:
                    show_overlay = not show_overlay
        keys = pygame.key.get_pressed()
        if keys[pygame.K_w] or keys[pygame.K_UP]:    throttle = 1.0
        if keys[pygame.K_s] or keys[pygame.K_DOWN]:  brake    = 1.0
        if keys[pygame.K_a] or keys[pygame.K_LEFT]:  steering = +1.0
        if keys[pygame.K_d] or keys[pygame.K_RIGHT]: steering = -1.0

        # ---- physics step ----
        state = car.step(DT, throttle=throttle, brake=brake, steering=steering)

        # ---- lap detection ----
        # Use the nearest track-segment index. When it advances past n_track/2
        # then jumps back near 0, that's a full-lap crossing.
        _, seg_idx = nearest_segment_distance(state.x, state.y, track_x, track_y)
        if last_segment_seen > n_track * 0.7 and seg_idx < n_track * 0.3:
            # Lap completed
            lap_time_s = time.time() - lap_start_t
            last_lap = lap_time_s
            if lap_time_s < best_lap:
                best_lap = lap_time_s
            if recording and len(rec_times) > 30:
                _save_lap(rec_times, rec_speeds, rec_thr, rec_brk,
                          rec_gears, rec_rpm, rec_x, rec_y, lap_time_s)
            rec_times.clear(); rec_speeds.clear(); rec_thr.clear()
            rec_brk.clear(); rec_gears.clear(); rec_rpm.clear()
            rec_x.clear(); rec_y.clear()
            lap_start_t = time.time()
        last_segment_seen = seg_idx

        on_track = is_on_track(state.x, state.y, track_x, track_y,
                                TRACK_WIDTH_M)

        if recording:
            rec_times.append(time.time() - lap_start_t)
            rec_speeds.append(state.v)
            rec_thr.append(throttle); rec_brk.append(brake)
            rec_gears.append(state.gear); rec_rpm.append(state.rpm)
            rec_x.append(state.x); rec_y.append(state.y)

        # ---- render ----
        screen.fill(BG)
        cam.update(state.x, state.y, lerp=0.10)

        # Track: render as two parallel strokes (asphalt + edge)
        screen_pts = [cam.w2s(track_x[i], track_y[i])
                       for i in range(len(track_x))]
        if len(screen_pts) > 1:
            pygame.draw.lines(screen, TRACK_COL, True, screen_pts,
                              int(TRACK_WIDTH_M * cam.zoom))
            pygame.draw.lines(screen, TRACK_EDGE, True, screen_pts, 2)

        # Start line
        x0 = track_x[0]; y0 = track_y[0]
        sx, sy = cam.w2s(x0, y0)
        pygame.draw.circle(screen, YELLOW, (sx, sy), 6)

        # Car
        pts_world = car_polygon(state.x, state.y, state.heading,
                                 length=5.5, width=2.0)
        pts_screen = [cam.w2s(px, py) for px, py in pts_world]
        pygame.draw.polygon(screen, CAR_COL, pts_screen)
        pygame.draw.polygon(screen, (255, 255, 255), pts_screen, 1)

        # ---- HUD ----
        if show_overlay:
            _draw_hud(screen, font_l, font_m, font_s, state,
                      throttle, brake, steering, time.time() - lap_start_t,
                      best_lap, last_lap, on_track, recording)
            minimap.draw(screen, ox=W - 240, oy=H - 240,
                         car_x=state.x, car_y=state.y)

        pygame.display.flip()
        clock.tick(FPS)

    pygame.quit()


# ---------- HUD ----------

def _bar(surface, x, y, w, h, frac, color):
    pygame.draw.rect(surface, (40, 40, 40), (x, y, w, h))
    inner = max(0, min(int(w * frac), w))
    pygame.draw.rect(surface, color, (x, y, inner, h))
    pygame.draw.rect(surface, (90, 90, 90), (x, y, w, h), 1)


def _fmt_time(t: float) -> str:
    if t is None or not math.isfinite(t):
        return "—.—"
    m = int(t // 60)
    s = t - 60 * m
    return f"{m}:{s:06.3f}"


def _draw_hud(surface, font_l, font_m, font_s, state, thr, brk, steer,
              live_t, best_lap, last_lap, on_track, recording):
    # Top-left block: speed / gear / RPM
    overlay = pygame.Surface((310, 200), pygame.SRCALPHA)
    overlay.fill(HUD_BG)
    surface.blit(overlay, (10, 10))
    surface.blit(font_l.render(f"{state.v * 3.6:5.0f}  km/h", True, TXT),
                 (24, 18))
    surface.blit(font_m.render(f"Gear  {state.gear}", True, TXT),  (24, 52))
    surface.blit(font_m.render(f"RPM   {state.rpm:5.0f}", True, TXT),(120, 52))
    surface.blit(font_s.render(f"a_long {state.a_long/9.81:+5.2f} g  "
                                f"a_lat {abs(state.a_lat)/9.81:5.2f} g",
                                True, GREY), (24, 80))
    _bar(surface, 24, 110, 270, 14, thr, GREEN)
    surface.blit(font_s.render("THR", True, TXT), (24, 95))
    _bar(surface, 24, 144, 270, 14, brk, RED)
    surface.blit(font_s.render("BRK", True, TXT), (24, 129))
    _bar(surface, 24, 178, 270, 12, (steer + 1) / 2, YELLOW)
    surface.blit(font_s.render("STEER", True, TXT), (24, 163))

    # Top-right block: timing
    overlay2 = pygame.Surface((280, 130), pygame.SRCALPHA)
    overlay2.fill(HUD_BG)
    surface.blit(overlay2, (W - 290, 10))
    surface.blit(font_m.render("LIVE",  True, GREY), (W - 280, 18))
    surface.blit(font_l.render(_fmt_time(live_t), True, TXT), (W - 280, 36))
    surface.blit(font_m.render("LAST", True, GREY),  (W - 280, 70))
    surface.blit(font_l.render(_fmt_time(last_lap), True, TXT),
                 (W - 280, 88))
    surface.blit(font_m.render("BEST", True, GREY),  (W - 140, 70))
    surface.blit(font_l.render(_fmt_time(best_lap), True, GREEN),
                 (W - 140, 88))

    # Bottom-left status
    status_color = GREEN if on_track else RED
    status_text  = "ON  TRACK" if on_track else "OFF TRACK"
    surface.blit(font_l.render(status_text, True, status_color), (20, H - 40))
    rec_text = "REC" if recording else "off"
    rec_color = RED if recording else GREY
    surface.blit(font_m.render(f"telemetry: {rec_text}", True, rec_color),
                 (20, H - 60))

    # Controls hint (bottom-center)
    surface.blit(font_s.render(
        "W/Up throttle · S/Down brake · A/D steer · R reset · T rec · TAB hide · ESC quit",
        True, GREY), (W // 2 - 360, H - 22))


def _save_lap(times, speeds, thr, brk, gears, rpm, xs, ys,
              lap_time_s: float) -> None:
    ts = time.strftime("%Y%m%d_%H%M%S")
    path = DATA / f"live_lap_{ts}.csv"
    n = len(times)
    times = np.asarray(times)
    speeds = np.asarray(speeds)
    xs = np.asarray(xs); ys = np.asarray(ys)
    # Distance: integrate speed over time
    distance = np.concatenate(([0.0], np.cumsum(np.diff(times) * speeds[:-1])))
    long_g = np.gradient(speeds, np.maximum(distance, 1e-3)) * speeds / 9.81
    dx = np.gradient(xs, distance); dy = np.gradient(ys, distance)
    heading = np.unwrap(np.arctan2(dy, dx))
    kappa = np.gradient(heading, distance)
    lat_g = kappa * speeds * speeds / 9.81

    tel = Telemetry(
        name=f"live_{ts}", lap_time_s=lap_time_s,
        vehicle_name="F1 2024 (rough, live)", track_name="Monza (live)",
        time=times, distance=distance, speed=speeds,
        throttle=np.asarray(thr), brake=np.asarray(brk, dtype=int),
        gear=np.asarray(gears, dtype=int), rpm=np.asarray(rpm),
        lat_g=lat_g, long_g=long_g,
        x=xs, y=ys,
    )
    tel.to_csv(path)
    print(f"Lap saved: {path}  ({lap_time_s:.3f} s)")


if __name__ == "__main__":
    main()
