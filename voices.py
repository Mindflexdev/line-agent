# Voice ID mapping: character -> language -> Cartesia voice ID
# Source: play.cartesia.ai
VOICE_MAP: dict[str, dict[str, str]] = {
    "Marcus": {
        "English": "3e39e9a5-585c-4f5f-bac6-5e4905c51095",
    },
    "Sarah": {
        "English": "db6b0ed5-d5d3-463d-ae85-518a07d3c2b4",
    },
    "Liam": {
        "English": "98a34ef2-2140-4c28-9c71-663dc4dd7022",
    },
    "Emily": {
        "English": "e8e5fffb-252c-436d-b842-8879b84445b6",
    },
}


def get_voice_id(character: str, language: str = "English") -> str:
    """Get Cartesia voice ID for a character + language combo."""
    char_voices = VOICE_MAP.get(character, {})
    # Fall back to English if language not available
    return char_voices.get(language, char_voices.get("English", ""))
