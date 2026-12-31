from arr_config import AUDIO_PROFILE_LANGUAGES


def save_resource(api, path, resource):
    if resource_id := resource.get("id"):
        api("PUT", f"{path}/{resource_id}", resource)
    else:
        api("POST", path, resource)


def matching_audio_format(resource, condition):
    if not resource or resource["includeCustomFormatWhenRenaming"] or len(resource["specifications"]) != 1:
        return False
    saved = resource["specifications"][0]
    return (
        all(saved[key] == value for key, value in condition.items() if key != "fields")
        and {field["name"]: field["value"] for field in saved["fields"]}
        == {field["name"]: field["value"] for field in condition["fields"]}
    )


def configure_audio_profiles(api, app_name, base_profile, *, allow_any_language=False):
    if not AUDIO_PROFILE_LANGUAGES:
        return
    languages = {language["name"]: language["id"] for language in api("GET", "/language")}
    profiles = {profile["name"]: profile for profile in api("GET", "/qualityprofile")}
    base = profiles.get(base_profile)
    required_languages = set(AUDIO_PROFILE_LANGUAGES.values())
    if allow_any_language:
        required_languages.add("Any")
    if base is None or not required_languages <= languages.keys():
        raise RuntimeError(f"{app_name} is missing {base_profile} or a configured audio language")

    profile_settings = {key: value for key, value in base.items() if key not in {"id", "formatItems"}}
    profile_settings.update(minFormatScore=100, cutoffFormatScore=100)
    if allow_any_language:
        # Radarr's base language filter must let the custom format decide.
        profile_settings["language"] = {"id": languages["Any"], "name": "Any"}

    formats = {item["name"]: item for item in api("GET", "/customformat")}
    for label, language in AUDIO_PROFILE_LANGUAGES.items():
        name = f"{label} Audio"
        condition = {
            "name": language,
            "implementation": "LanguageSpecification",
            "negate": False,
            "required": True,
            "fields": [
                {"name": "value", "value": languages[language]},
                {"name": "exceptLanguage", "value": False},
            ],
        }
        existing = formats.get(name)
        if not matching_audio_format(existing, condition):
            resource = (existing or {}) | {
                "name": name,
                "includeCustomFormatWhenRenaming": False,
                "specifications": [condition],
            }
            save_resource(api, "/customformat", resource)

    # Both apps require every custom format to appear in each profile.
    formats = api("GET", "/customformat")
    for label in AUDIO_PROFILE_LANGUAGES:
        audio_format = f"{label} Audio"
        name = f"{base_profile} ({label})"
        settings = profile_settings | {"name": name}
        scores = [
            {"format": item["id"], "name": item["name"], "score": 100 if item["name"] == audio_format else 0}
            for item in formats
        ]
        existing = profiles.get(name)
        if existing and all(existing.get(key) == value for key, value in settings.items()) and (
            {item["format"]: item["score"] for item in existing["formatItems"]}
            == {item["format"]: item["score"] for item in scores}
        ):
            continue
        resource = (existing or {}) | settings | {"formatItems": scores}
        save_resource(api, "/qualityprofile", resource)
