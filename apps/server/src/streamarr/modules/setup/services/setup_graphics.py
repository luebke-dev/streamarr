"""Project the bundled runner's inventory into setup without exposing paths or credentials."""

from streamarr.modules.computing.services import runners


def inventory(host: runners.Host, sample: runners.Capabilities | None) -> dict:
    policy = host.policy
    roles = set(policy.roles).intersection(sample.roles if sample else [])
    cards = []
    for gpu in sample.devices if sample else []:
        card = gpu.model_dump(exclude={"decode"}, exclude_none=True)
        card.update(accessible=True, transcoding=False)
        cards.append(card)
    encoder = "cpu"
    if "video" in roles:
        for card in cards:
            if "video" in card["roles"] and policy.video_gpu in ("auto", card["id"]):
                card["transcoding"] = True
                encoder = (
                    card.get("encoder")
                    or {"NVIDIA": "nvenc", "Intel": "qsv", "AMD": "vaapi"}[
                        card["vendor"]
                    ]
                )
                break
    return {
        "devices": cards,
        "encoder": encoder,
        "gaming_ready": "gaming" in roles,
        "video_ready": "video" in roles,
        "runner_ready": sample is not None,
    }


async def setup_inventory(db):
    node = await runners.by_id(runners.PRIMARY, db)
    return inventory(node, await node.sample())


async def gaming_ready() -> bool:
    return bool(await runners.candidates("gaming"))


async def assignments(choices: dict, db) -> dict:
    """Check all submitted IDs against the same runner that will execute them."""
    rows = await runners.registry(db)
    initial = next(row for row in rows if row.id == runners.PRIMARY)
    caps = await runners.host(initial).sample(fresh=True)
    devices = {g.id: g for g in caps.devices} if caps else {}
    result = {}
    for role, choice in choices.items():
        if role not in ("gaming", "video", "ai"):
            raise ValueError("Invalid graphics role")
        if choice == "auto":
            continue
        if choice != "cpu" and (
            choice not in devices or role not in devices[choice].roles
        ):
            raise ValueError("Unknown graphics device")
        if role == "ai":
            result["computing.ai_device"] = (
                "cpu" if choice == "cpu" else "gpu:" + choice
            )
        else:
            setattr(initial, role + "_gpu", choice)
    result[runners.STORAGE_KEY] = [r.model_dump() for r in rows]
    return result
