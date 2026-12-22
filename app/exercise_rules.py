"""Initial side-view recognition thresholds, pending device calibration."""
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class RecognitionConfig:
    min_visibility: float = 0.5
    window_seconds: float = 1.5
    min_samples: int = 3
    min_motion_seconds: float = 0.15
    motion_degrees: float = 12.0
    stable_frames: int = 3
    stable_seconds: float = 0.2
    hold_seconds: float = 2.0
    max_frame_gap: float = 0.8
    upright_degrees: float = 35.0
    horizontal_min: float = 55.0
    horizontal_max: float = 125.0
    pushup_hip_min: float = 145.0
    knee_bent_degrees: float = 155.0
    standing_knee_degrees: float = 145.0
    squat_foot_separation: float = 0.35
    lunge_foot_separation: float = 0.55


@dataclass(frozen=True)
class CounterRule:
    start: float
    peak: float
    returned: float
    peak_release: float
    min_duration: float = 0.4
    max_duration: float = 12.0
    peak_seconds: float = 0.08
    max_gap: float = 0.8


COUNTER_RULES = {
    "squat": CounterRule(start=145, peak=105, returned=155, peak_release=115),
    "pushup": CounterRule(start=140, peak=95, returned=155, peak_release=110),
    "lunge": CounterRule(start=145, peak=105, returned=155, peak_release=115),
    "curl": CounterRule(start=145, peak=65, returned=155, peak_release=80),
}


RANGE_TARGETS = {"squat": 80, "pushup": 85, "lunge": 80, "curl": 115}


def training_rules(standards):
    """Freeze admin settings for this session, including return hysteresis."""
    rules = dict(COUNTER_RULES)
    targets = dict(RANGE_TARGETS)
    for name, standard in standards.items():
        default = rules[name]
        peak = standard["peak"]
        release = peak + default.peak_release - default.peak
        rules[name] = replace(default, peak=peak, peak_release=release)
        targets[name] = standard["range_target"]
    return rules, targets
