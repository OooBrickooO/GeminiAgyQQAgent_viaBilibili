"""当前 Agent 的性格养成管理接口。"""
import config


def plasticity_error(message: str, feature_enabled: bool = False) -> dict:
    return {
        "success": False, "feature_enabled": feature_enabled,
        "state": {}, "traits_meta": {}, "prompt_preview": "", "message": str(message),
    }


def get_plasticity_overview() -> dict:
    if not config.FEATURE_PLASTICITY:
        return {**plasticity_error("当前角色未开启性格养成"), "success": True}
    try:
        from social.plasticity import get_plasticity_overview_data
        return {**get_plasticity_overview_data(), "success": True, "message": ""}
    except (ValueError, TypeError, KeyError, IndexError, OSError) as exc:
        return plasticity_error(str(exc), feature_enabled=True)


def manage_plasticity_api(action: str = "", **params) -> dict:
    if not config.FEATURE_PLASTICITY:
        return plasticity_error("当前角色未开启性格养成")
    from social import plasticity

    actions = {
        "settings": plasticity.update_plasticity_settings,
        "set_trait": plasticity.set_trait_value,
        "toggle_lock": plasticity.set_trait_locked,
        "reset_traits": plasticity.reset_traits_to_baseline,
        "add_narrative": plasticity.add_narrative_item,
        "update_narrative": plasticity.update_narrative_item,
        "delete_narrative": plasticity.delete_narrative_item,
        "add_exemplar": plasticity.add_manual_exemplar,
        "pin_exemplar": plasticity.pin_exemplar,
        "delete_exemplar": plasticity.delete_exemplar,
        "settle_now": plasticity.settle_plasticity_evolution,
        "approve_proposal": plasticity.approve_pending_proposal,
        "reject_proposal": plasticity.reject_pending_proposal,
        "rollback": plasticity.rollback_to_snapshot,
        "reset_all": plasticity.reset_all_plasticity,
    }
    action = str(action).strip().lower()
    try:
        if action not in actions:
            raise ValueError(f"不支持的养成操作 {action!r}")
        if action in ("settings", "add_exemplar"):
            field = "settings" if action == "settings" else "exemplar"
            nested = params.pop(field, {})
            if not isinstance(nested, dict):
                raise ValueError(f"{field} 应为 JSON 对象")
            params = {**nested, **params}
        if action in ("update_narrative", "delete_narrative") and "index_or_key" not in params:
            lookup = "key" if params.get("section") == "relational_stances" else "index"
            params["index_or_key"] = params.pop(lookup)
        if action in ("pin_exemplar", "delete_exemplar", "rollback") and "id" in params:
            field = "snapshot_id" if action == "rollback" else "ex_id"
            params[field] = params.pop("id")
        if action == "settle_now":
            if params:
                raise ValueError("手动结算无需参数")
            pre_state = plasticity.get_plasticity_overview_data()["state"]
            if not pre_state["settings"]["enabled"]:
                raise ValueError("性格养成当前已暂停，请先启用后再结算")
            if pre_state.get("pending_proposal"):
                raise ValueError("当前已有待审批提案，请先批准或驳回")
            result = actions[action]()
            if not result:
                message = "暂无需要结算的有效变动"
            else:
                post_state = plasticity.get_plasticity_overview_data()["state"]
                message = "已生成待审批演化提案" if post_state.get("pending_proposal") else "已完成性格演化结算"
        else:
            result = actions[action](**params)
            message = "操作已完成"
    except (KeyError, ValueError, TypeError, IndexError, OSError, OverflowError) as exc:
        return {**get_plasticity_overview(), "success": False, "message": str(exc)}
    overview = get_plasticity_overview()
    if overview["success"]:
        overview["message"] = message
    return overview
