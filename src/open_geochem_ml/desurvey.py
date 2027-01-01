"""Place drill intervals in 3D from downhole surveys, by the minimum curvature method."""

from typing import Optional

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

METRES_PER_DEGREE = 111_320.0  # one degree of latitude; longitude is scaled by cos(latitude)


class Survey(BaseModel):
    """One downhole survey reading. Dip is negative downwards: -90 is a vertical hole."""

    hole_id: str = Field(..., min_length=1)
    depth_m: float = Field(..., ge=0.0)
    azimuth_deg: float = Field(..., ge=0.0, le=360.0, description="Clockwise from true north.")
    dip_deg: float = Field(..., ge=-90.0, le=90.0, description="Negative down, 0 horizontal.")
    method: Optional[str] = None


def hole_offsets(depth: np.ndarray, azimuth: np.ndarray, dip: np.ndarray, at: np.ndarray) -> np.ndarray:
    """
    Offsets (east, north, up) in metres from the collar at each depth in 'at'.

    The first reading is carried up to the collar and the last is carried down the hole.
    """
    order = np.argsort(depth, kind="stable")
    depth, azimuth, dip = depth[order], np.radians(azimuth[order]), np.radians(dip[order])
    if (np.diff(depth) == 0).any():
        raise ValueError("A hole has two survey readings at the same depth.")
    tangent = np.column_stack([np.cos(dip) * np.sin(azimuth), np.cos(dip) * np.cos(azimuth), np.sin(dip)])
    if depth[0] > 0:
        depth, tangent = np.r_[0.0, depth], np.vstack([tangent[:1], tangent])

    step = np.diff(depth)
    position = np.zeros((len(depth), 3))
    if len(step):
        position[1:] = np.cumsum(_arc(tangent[:-1], tangent[1:], step, np.ones(len(step))), axis=0)

    at = np.asarray(at, dtype=float)
    i = np.clip(np.searchsorted(depth, at, side="right") - 1, 0, len(depth) - 1)
    inside = i < len(depth) - 1
    out = position[i] + (at - depth[i])[:, None] * tangent[i]
    if inside.any():
        j = i[inside]
        out[inside] = position[j] + _arc(tangent[j], tangent[j + 1], step[j], (at[inside] - depth[j]) / step[j])
    return out


def _arc(t0: np.ndarray, t1: np.ndarray, length: np.ndarray, fraction: np.ndarray) -> np.ndarray:
    """Displacement along 'fraction' of the circular arc of 'length' that turns t0 into t1."""
    angle = np.arccos(np.clip((t0 * t1).sum(axis=1), -1.0, 1.0))
    straight = angle < 1e-6
    safe = np.where(straight, 1.0, angle)
    sine = np.where(straight, 1.0, np.sin(safe))
    sine = np.where(np.abs(sine) < 1e-9, 1e-9, sine)
    part = safe * fraction
    b = (1.0 - np.cos(part)) / sine
    a = np.sin(part) - b * np.cos(safe)
    curved = (length / safe)[:, None] * (a[:, None] * t0 + b[:, None] * t1)
    line = (length * fraction)[:, None] * t0
    return np.where(straight[:, None], line, curved)


def place_intervals(samples: pd.DataFrame, surveys: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """
    Move each drill interval from the collar to its midpoint.

    Adds mid_elev_m and updates latitude and longitude. Holes without a survey are treated as
    vertical and listed in the second result, so the assumption is never silent.
    """
    out = samples.copy()
    out["mid_elev_m"] = np.nan
    drill = out["hole_id"].notna() & out["from_m"].notna() & out["to_m"].notna()
    by_hole = dict(tuple(surveys.groupby("hole_id"))) if len(surveys) else {}
    unsurveyed = []
    for hole, rows in out[drill].groupby("hole_id"):
        mid = ((rows["from_m"] + rows["to_m"]) / 2).to_numpy(dtype=float)
        s = by_hole.get(hole)
        if s is None:
            unsurveyed.append(hole)
            offset = np.column_stack([np.zeros_like(mid), np.zeros_like(mid), -mid])
        else:
            offset = hole_offsets(*(s[c].to_numpy(dtype=float) for c in ("depth_m", "azimuth_deg", "dip_deg")), mid)
        lat = rows["latitude"].to_numpy(dtype=float)
        out.loc[rows.index, "latitude"] = lat + offset[:, 1] / METRES_PER_DEGREE
        out.loc[rows.index, "longitude"] = rows["longitude"].to_numpy(dtype=float) + offset[:, 0] / (
            METRES_PER_DEGREE * np.cos(np.radians(lat))
        )
        out.loc[rows.index, "mid_elev_m"] = rows["elevation_m"].to_numpy(dtype=float) + offset[:, 2]
    return out, unsurveyed
