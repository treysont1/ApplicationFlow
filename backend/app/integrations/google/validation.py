def is_valid_email_address(value: str) -> bool:
    if len(value) > 320 or value.count("@") != 1 or not value.isprintable():
        return False
    local_part, domain = value.split("@")
    return bool(local_part and domain) and not any(
        character.isspace() for character in value
    )
