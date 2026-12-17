import html
import re

from aiogram.utils.formatting import CustomEmoji


EMOJI_IDS = {
    "clear": "5408832111773757273",
    "account": "5258011929993026890",
    "info": "5258503720928288433",
    "pepe_hello": "5897948935971933748",
    "rika_thinking": "5290011575241958859",
    "pepe_thinking": "6032593965973245196",
    "bunny": "5408965603652285751",
    "turtle": "5409076224829962116",
    "yes": "5260726538302660868",
    "no": "5260342697075416641",
    "link": "5260730055880876557",
    "hat": "5258334872878980409",
    "warning": "5258474669769497337",
    "bot": "5258093637450866522",
    "settings": "5258096772776991776",
    "star": "5874948844935974490",
    "edit": "5886330010054168711",
    "lock": "5832546462478635761",
    "unlock": "5258514780469075716",
    "add": "5877219383691972108",
    "search": "5874960879434338403",
    "refresh": "5260687119092817530",
    "back": "5877536313623711363",
    "next": "5877468380125990242",
    "done": "5825794181183836432",
    "cancel": "5872829476143894491",
    "folder": "5875206779196935950",
    "document": "5258477770735885832",
    "chat": "5886666250158870040",
    "profile": "5771887475421090729",
    "stats": "5877485980901971030",
    "users": "5258513401784573443",
    "book": "5258328383183396223",
}


class CustomEmojis:
    clear = CustomEmoji("🗑", custom_emoji_id=EMOJI_IDS["clear"])
    account = CustomEmoji("👤", custom_emoji_id=EMOJI_IDS["account"])
    info = CustomEmoji("ℹ️", custom_emoji_id=EMOJI_IDS["info"])
    pepe_hello = CustomEmoji("✋", custom_emoji_id=EMOJI_IDS["pepe_hello"])
    rika_thinking = CustomEmoji("🤔", custom_emoji_id=EMOJI_IDS["rika_thinking"])
    pepe_thinking = CustomEmoji("🤔", custom_emoji_id=EMOJI_IDS["pepe_thinking"])
    bunny = CustomEmoji("➡️", custom_emoji_id=EMOJI_IDS["bunny"])
    turtle = CustomEmoji("⬅️", custom_emoji_id=EMOJI_IDS["turtle"])
    yes = CustomEmoji("✅", custom_emoji_id=EMOJI_IDS["yes"])
    no = CustomEmoji("❌", custom_emoji_id=EMOJI_IDS["no"])
    link = CustomEmoji("⛓", custom_emoji_id=EMOJI_IDS["link"])
    hat = CustomEmoji("🎓", custom_emoji_id=EMOJI_IDS["hat"])
    warning = CustomEmoji("❗️", custom_emoji_id=EMOJI_IDS["warning"])
    bot = CustomEmoji("🤖", custom_emoji_id=EMOJI_IDS["bot"])
    settings = CustomEmoji("⚙", custom_emoji_id=EMOJI_IDS["settings"])
    star = CustomEmoji("⭐", custom_emoji_id=EMOJI_IDS["star"])
    edit = CustomEmoji("✏️", custom_emoji_id=EMOJI_IDS["edit"])
    lock = CustomEmoji("🔒", custom_emoji_id=EMOJI_IDS["lock"])
    unlock = CustomEmoji("🔓", custom_emoji_id=EMOJI_IDS["unlock"])
    add = CustomEmoji("➕", custom_emoji_id=EMOJI_IDS["add"])
    search = CustomEmoji("🔎", custom_emoji_id=EMOJI_IDS["search"])
    refresh = CustomEmoji("🔄", custom_emoji_id=EMOJI_IDS["refresh"])
    back = CustomEmoji("⬅️", custom_emoji_id=EMOJI_IDS["back"])
    next = CustomEmoji("➡️", custom_emoji_id=EMOJI_IDS["next"])
    folder = CustomEmoji("📁", custom_emoji_id=EMOJI_IDS["folder"])
    document = CustomEmoji("📄", custom_emoji_id=EMOJI_IDS["document"])
    chat = CustomEmoji("💬", custom_emoji_id=EMOJI_IDS["chat"])
    profile = CustomEmoji("👤", custom_emoji_id=EMOJI_IDS["profile"])
    stats = CustomEmoji("📊", custom_emoji_id=EMOJI_IDS["stats"])
    users = CustomEmoji("👥", custom_emoji_id=EMOJI_IDS["users"])
    book = CustomEmoji("📚", custom_emoji_id=EMOJI_IDS["book"])


EMOJI_HTML = {
    "🗑": "clear",
    "👤": "account",
    "ℹ️": "info",
    "ℹ": "info",
    "✋": "pepe_hello",
    "🤔": "rika_thinking",
    "➡️": "bunny",
    "⬅️": "turtle",
    "✅": "yes",
    "❌": "no",
    "⛓": "link",
    "🎓": "hat",
    "❗️": "warning",
    "❗": "warning",
    "🤖": "bot",
    "⚙": "settings",
    "⚙️": "settings",
    "⭐": "star",
    "⭐️": "star",
    "✏️": "edit",
    "✏": "edit",
    "🔒": "lock",
    "🔓": "unlock",
    "➕": "add",
    "🔎": "search",
    "🔍": "search",
    "🔄": "refresh",
    "📁": "folder",
    "📂": "folder",
    "📄": "document",
    "🧾": "document",
    "💬": "chat",
    "🌍": "unlock",
    "📚": "book",
    "📖": "book",
    "📝": "edit",
    "📊": "stats",
    "👥": "users",
    "🧪": "info",
    "💡": "info",
    "⏳": "info",
    "✨": "star",
    "🎁": "star",
}


def html_with_emoji(text: str) -> str:
    escaped = html.escape(text)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", escaped, flags=re.DOTALL)
    escaped = re.sub(r"\*(.+?)\*", r"<b>\1</b>", escaped, flags=re.DOTALL)
    escaped = re.sub(r"`(.+?)`", r"<code>\1</code>", escaped, flags=re.DOTALL)
    for emoji, name in sorted(EMOJI_HTML.items(), key=lambda item: -len(item[0])):
        escaped = escaped.replace(
            emoji,
            f'<tg-emoji emoji-id="{EMOJI_IDS[name]}">{emoji}</tg-emoji>',
        )
    return escaped
