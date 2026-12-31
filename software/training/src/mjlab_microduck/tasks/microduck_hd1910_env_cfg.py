"""Microduck geometry with LuwuDynamics' public 1910 M6 actuator baseline.

Parameters and provenance: robot/hd1910/. This does not replace the robot's
measured mass/inertia, calibration, or runtime gain/IMU integration.
"""

from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from mjlab.envs import ManagerBasedRlEnvCfg
from mjlab.managers import RewardTermCfg
from mjlab.managers.scene_entity_config import SceneEntityCfg

from mjlab_microduck.actuator.feetech_bam import FeetechBamActuatorCfg
from mjlab_microduck.robot.microduck_constants import ZERO_HOME_FRAME
from mjlab_microduck.tasks import mdp as microduck_mdp
from mjlab_microduck.tasks.symmetry import SYMMETRY_CFG
from .microduck_velocity_env_cfg import MicroduckRlCfg, make_microduck_velocity_env_cfg


HD1910_M6_JSON = Path(__file__).resolve().parents[1] / "robot" / "hd1910" / "1910_m6.json"


def make_microduck_hd1910_velocity_env_cfg(
    play: bool = False,
    rough: bool = False,
    home: str = "stand",
) -> ManagerBasedRlEnvCfg:
    """home="stand" keeps the official STAND2 pose; home="zero" trains around
    the all-zero (Studio Zero Pose) default joint position."""
    if home not in ("stand", "zero"):
        raise ValueError(f"home must be 'stand' or 'zero', got {home!r}")
    cfg = make_microduck_velocity_env_cfg(play=play, rough=rough)
    # The base factory uses a module-level EntityCfg shared by other tasks.
    # Copy before replacing actuators, including nested home-pose dictionaries.
    robot = deepcopy(cfg.scene.entities["robot"])
    assert robot.articulation is not None
    robot.articulation.actuators = (
        FeetechBamActuatorCfg(
            json_path=str(HD1910_M6_JSON),
            target_names_expr=(r"^(?!passive_).*",),
            kp_fw=5.0,
            vin_range=(7.4, 8.0),
            vin_drop_gain_range=(0.0, 0.2),
            vin_min=7.0,
            delay_min_lag=3,
            delay_max_lag=6,
        ),
    )
    if home == "zero":
        robot.init_state = deepcopy(ZERO_HOME_FRAME)
        _add_joint_limit_guards(cfg)
    cfg.scene.entities["robot"] = robot
    return cfg


def _add_joint_limit_guards(cfg: ManagerBasedRlEnvCfg) -> None:
    """Stop the policy parking a joint on its mechanical stop.

    On the real duck (2026-12-30/31) the first ZeroPose policy drove
    right_hip_yaw onto its 30 deg stop within ~1.5 s of balancing (commanding
    ~68 deg) while left_hip_yaw sat at ~11 deg, giving a limp. Nothing in the
    reward cost that: the low-kp servo can be commanded far past a stop for
    free. Penalise both the command (over-drive past limit + overshoot) and the
    joint itself entering a band next to its hard limit, with hip yaw guarded
    hardest.
    """
    cfg.rewards["action_over_limit"] = RewardTermCfg(
        func=microduck_mdp.action_over_limit_penalty,
        weight=-1.0,
        params={"action_name": "joint_pos", "overshoot": 0.2},
    )
    cfg.rewards["hip_yaw_limit_proximity"] = RewardTermCfg(
        func=microduck_mdp.joint_pos_limit_proximity,
        weight=-5.0,
        params={"asset_cfg": SceneEntityCfg("robot", joint_names=(r".*_hip_yaw$",)), "margin": 0.15},
    )
    cfg.rewards["leg_limit_proximity"] = RewardTermCfg(
        func=microduck_mdp.joint_pos_limit_proximity,
        weight=-1.0,
        params={"asset_cfg": SceneEntityCfg("robot", joint_names=(r".*_(hip_roll|hip_pitch|knee|ankle)$",)),
                "margin": 0.1},
    )


MicroduckHD1910RlCfg = replace(
    deepcopy(MicroduckRlCfg),
    experiment_name="microduck_hd1910_velocity",
    run_name="hd1910_m6_luwu",
    logger="tensorboard",
)


MicroduckHD1910ZeroPoseRlCfg = replace(
    deepcopy(MicroduckRlCfg),
    experiment_name="microduck_hd1910_velocity_zeropose",
    run_name="hd1910_m6_luwu_zeropose_v2",
    logger="tensorboard",
    # Mirror loss so left and right legs learn the same gait (the v1 policy
    # used the right hip yaw far more than the left).
    algorithm=replace(deepcopy(MicroduckRlCfg.algorithm), symmetry_cfg=SYMMETRY_CFG),
)
