import os
import sys
import traceback

import requests
import telebot
from dotenv import load_dotenv
from telebot import types
from telebot.custom_filters import IsDigitFilter

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID")
SITE_URL = os.getenv("SITE_URL", "https://klapa.net").rstrip("/")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "backend", "database.db")
UPLOAD_DIR = os.path.join(BASE_DIR, "uploads")
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
from backend.db import get_db
from backend.listing_service import ListingServiceError, create_offer_listing, normalize_phone
from backend.migrations import init_db
from backend.security import upsert_user, approve_challenge, challenge_open
from backend.search import search_clause, bot_filters, save_preferences as store_preferences
from backend.lifecycle import manage_listing, review_listing as moderate_listing, expire_listings, effective_status
from backend.notifications import start_worker
from backend.storage import UPLOAD_DIR as SHARED_UPLOAD_DIR, delete_photo, validate_storage
from backend.drafts import draft_data, clear_draft
from backend.catalogs import DISTRICTS, DISTRICT_CENTERS, DISTRICT_ALIASES, UNIVERSITIES, HOUSING_TYPES, AMENITIES, STATUS_LABELS, PRICE_MIN, PRICE_MAX
UPLOAD_DIR = SHARED_UPLOAD_DIR

bot = telebot.TeleBot(TOKEN or "0:disabled", use_class_middlewares=True)

bot.add_custom_filter(IsDigitFilter())


class AddListingStates:
    rules_confirm = "rules_confirm"
    gender_author = "gender_author"
    location = "location"
    university = "university"
    district = "district"
    housing_type = "housing_type"
    room_count = "room_count"
    price = "price"
    roommates_needed = "roommates_needed"
    preferred_gender = "preferred_gender"
    amenities = "amenities"
    description = "description"
    phone_visibility = "phone_visibility"
    phone = "phone"
    photos = "photos"
    confirm = "confirm"


class SearchStates:
    gender_author = "search_gender_author"
    preferred_gender = "search_preferred_gender"
    price_min = "search_price_min"
    price_max = "search_price_max"
    amenities = "search_amenities"
    location_choice = "search_location_choice"
    district = "search_district"





AMENITY_LABELS = {key: label for key, label, _ in AMENITIES}
AMENITY_COLUMNS = {key: column for key, _, column in AMENITIES}
MAX_INLINE_RESULTS = 8
SEARCH_LIMIT = 30












def main_menu_markup():
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("📢 E'lon joylashtirish", callback_data="type_offer"),
        types.InlineKeyboardButton("🔍 Xonadosh/joy qidirish", callback_data="type_seek"),
        types.InlineKeyboardButton("🗺 Xaritani ochish", url=f"{SITE_URL}/xarita"),
    )
    return markup


def chunked_markup(buttons, row_width=2):
    markup = types.InlineKeyboardMarkup(row_width=row_width)
    markup.add(*buttons)
    return markup


def gender_label(value):
    return {"male": "Erkak", "female": "Ayol", "any": "Farqi yo'q"}.get(value or "", "-")


def format_price(value):
    try:
        return f"{int(value):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "-"


def parse_optional_price(text):
    text = (text or "").strip().replace(" ", "")
    if text.lower() == "/skip":
        return None, None
    if not text.isdigit():
        return None, "Narxni raqam bilan yozing yoki /skip yuboring."
    value = int(text)
    if value > PRICE_MAX:
        return None, f"Narx 0 dan {format_price(PRICE_MAX)} so'mgacha bo'lishi kerak."
    return value, None




def normalize_district_name(value):
    if not value:
        return None
    cleaned = str(value).lower()
    for suffix in ["district", "tumani", "район", "тумани", "tuman"]:
        cleaned = cleaned.replace(suffix, "")
    cleaned = cleaned.replace("ʻ", "'").replace("’", "'").replace("`", "'")
    cleaned = " ".join(cleaned.replace("-", " ").split())
    for key, district in DISTRICT_ALIASES.items():
        normalized_key = " ".join(key.replace("-", " ").split())
        if normalized_key in cleaned:
            return district
    return None


def nearest_district(lat, lng):
    def distance_sq(center):
        center_lat, center_lng = center
        return (lat - center_lat) ** 2 + (lng - center_lng) ** 2

    return min(DISTRICT_CENTERS.items(), key=lambda item: distance_sq(item[1]))[0]


def detect_district(lat, lng):
    try:
        response = requests.get(
            "https://nominatim.openstreetmap.org/reverse",
            params={
                "format": "jsonv2",
                "lat": lat,
                "lon": lng,
                "accept-language": "uz,en,ru",
                "zoom": 13,
            },
            headers={"User-Agent": "sigamiz-bot/1.0"},
            timeout=4,
        )
        response.raise_for_status()
        address = response.json().get("address", {})
        for key in ("city_district", "suburb", "borough", "county", "municipality"):
            district = normalize_district_name(address.get(key))
            if district:
                return district
    except Exception:
        pass
    return nearest_district(lat, lng)


def is_banned(user_id):
    conn = get_db()
    try:
        return conn.execute("SELECT 1 FROM banned_users WHERE telegram_user_id = ?", (user_id,)).fetchone() is not None
    finally:
        conn.close()


def mark_bot_started(user):
    conn=get_db()
    try:
        upsert_user(conn.cursor(),user.id,user.username,user.first_name,user.last_name,bot_started=True)
        conn.commit()
    finally:
        conn.close()









def save_search_preferences(user_id,filters):
    """Store already-normalized bot filters (see backend.search.bot_filters)."""
    conn=get_db()
    try:
        store_preferences(conn.cursor(),user_id,filters)
        conn.commit()
    finally:
        conn.close()







def is_admin_chat(message):
    if not ADMIN_CHAT_ID:
        return False
    allowed_ids = {item.strip() for item in ADMIN_CHAT_ID.split(",") if item.strip()}
    return str(message.chat.id) in allowed_ids




def has_active_listing(user_id):
    conn=get_db()
    try:
        return conn.execute("SELECT 1 FROM listings WHERE telegram_user_id=? AND (status='hidden_pending_review' OR (status='active' AND datetime(expires_at)>datetime('now')))",(user_id,)).fetchone() is not None
    finally:
        conn.close()



def get_listing_photo_column(cursor):
    columns = {row[1] for row in cursor.execute("PRAGMA table_info(listing_photos)").fetchall()}
    if "photo_path" in columns:
        return "photo_path"
    if "file_path" in columns:
        return "file_path"
    return "file_path"










def amenities_markup(prefix="amenity"):
    buttons = [
        types.InlineKeyboardButton(label, callback_data=f"{prefix}_{key}")
        for key, label, _ in AMENITIES
    ]
    buttons.append(types.InlineKeyboardButton("✅ Tayyor", callback_data=f"{prefix}_done"))
    return chunked_markup(buttons, row_width=2)


def districts_markup(prefix="dist"):
    buttons = [types.InlineKeyboardButton(dist, callback_data=f"{prefix}_{dist}") for dist in DISTRICTS]
    return chunked_markup(buttons, row_width=2)


def cancel_flow(user_id, chat_id, text="Bekor qilindi."):
    clear_draft(user_id, chat_id)
    bot.send_message(chat_id, text, reply_markup=main_menu_markup())


@bot.message_handler(commands=['start'])
def send_welcome(message):
    mark_bot_started(message.from_user)
    parts=(message.text or '').split(maxsplit=1)
    payload=parts[1].strip() if len(parts)>1 else ''
    if payload.startswith('web_'):
        with draft_data(message.from_user.id,message.chat.id) as data:
            if data.get('flow_step')!='web_login':
                # A repeated login link must not overwrite the step of the user's real draft.
                data['web_login_previous_step']=data.get('flow_step')
            data['web_login_token']=payload[4:]
            data['flow_step']='web_login'
        bot.reply_to(message,f"{SITE_URL} saytiga kirishni tasdiqlash uchun SAYTDA ko'rsatilgan 6 raqamli kodni yuboring. Faqat o'zingiz kirishni boshlagan bo'lsangiz tasdiqlang. Boshqa odam yuborgan havolani tasdiqlamang. /cancel — bekor qilish.")
        return
    bot.reply_to(message,'Sigamiz: e’lon joylashtiring yoki uy qidiring.',reply_markup=main_menu_markup())



def finish_web_login(user_id, chat_id):
    """Leave the web-login step and return to the draft the user had before the login link."""
    with draft_data(user_id, chat_id) as data:
        data.pop('web_login_token', None)
        previous = data.pop('web_login_previous_step', None)
        if previous:
            data['flow_step'] = previous
        else:
            data.pop('flow_step', None)


@bot.message_handler(commands=["cancel"])
def cancel_command(message):
    with draft_data(message.from_user.id, message.chat.id) as data:
        login_pending = bool(data.get('web_login_token'))
    if login_pending:
        finish_web_login(message.from_user.id, message.chat.id)
        bot.send_message(message.chat.id, "Saytga kirish bekor qilindi.", reply_markup=main_menu_markup())
        return
    cancel_flow(message.from_user.id, message.chat.id)


@bot.message_handler(commands=["add"])
def start_add_flow(message):
    mark_bot_started(message.from_user)
    if is_banned(message.from_user.id):
        bot.reply_to(message, "Sizga bu botdan foydalanish taqiqlangan.")
        return
    bot.reply_to(message, "Nima qilmoqchisiz?", reply_markup=main_menu_markup())


# Registered before the flow handlers: telebot dispatches to the first matching handler,
# so a command typed mid-flow (e.g. /my while entering the price) must not be taken as input.
@bot.message_handler(commands=["my"])
def my_listings(message):
    try:
        conn = get_db()
        try:
            cursor = conn.cursor()
            expire_listings(cursor)
            conn.commit()
            listings = cursor.execute(
                "SELECT * FROM listings WHERE telegram_user_id = ? AND status != 'removed' ORDER BY created_at DESC, id DESC",
                (message.from_user.id,),
            ).fetchall()
        finally:
            conn.close()

        if not listings:
            bot.reply_to(message, "Sizda e'lon yo'q. Yangi e'lon uchun /add yuboring.")
            return

        for listing in listings:
            text = (
                f"ID: {listing['id']}\n"
                f"📍 {listing['district'] or '-'}, {listing['university'] or '-'}\n"
                f"Narx: {format_price(listing['price_per_person'])} so'm\n"
                f"Holat: {STATUS_LABELS.get(effective_status(listing), 'Tekshiruvda')}"
            )
            bot.send_message(message.chat.id, text, reply_markup=manage_markup(listing['id']))
    except Exception:
        print(f"ERROR in my_listings: {traceback.format_exc()}")
        bot.reply_to(message, "E'lonlarni olishda xatolik yuz berdi.")


def manage_markup(listing_id):
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("O'chirish", callback_data=f"del_{listing_id}"),
        types.InlineKeyboardButton("7 kunga uzaytirish", callback_data=f"ext_{listing_id}"),
    )
    return markup


def owns_listing(listing_id, user_id):
    conn = get_db()
    try:
        return conn.execute("SELECT 1 FROM listings WHERE id = ? AND telegram_user_id = ?", (listing_id, user_id)).fetchone() is not None
    finally:
        conn.close()


@bot.message_handler(commands=['review'])
def review_listing(message):
    if not is_admin_chat(message):
        bot.reply_to(message,'Bu buyruq faqat admin chat uchun.');return
    parts=(message.text or '').split()
    if len(parts)!=3 or not parts[1].isdigit() or parts[2] not in ('approve','ban'):
        bot.reply_to(message,'Format: /review <id> approve|ban');return
    conn=get_db()
    try:
        status=moderate_listing(conn.cursor(),int(parts[1]),parts[2])
        conn.commit()
        bot.reply_to(message,f'E’lon {parts[1]}: {status}')
    except ListingServiceError as exc:
        conn.rollback();bot.reply_to(message,exc.message)
    except Exception as exc:
        conn.rollback()
        if getattr(exc,'pgcode',None)=='23505' or 'UNIQUE constraint' in str(exc):
            bot.reply_to(message,'Muallifda boshqa faol e’lon bor.')
        else:
            traceback.print_exc();bot.reply_to(message,'Saqlab bo‘lmadi. Qayta urinib ko‘ring.')
    finally:
        conn.close()



@bot.callback_query_handler(func=lambda call: call.data == "type_offer")
def handle_type_offer(call):
    mark_bot_started(call.from_user)
    bot.answer_callback_query(call.id)
    if is_banned(call.from_user.id):
        bot.send_message(call.message.chat.id, "Sizga bu botdan foydalanish taqiqlangan.")
        return
    if has_active_listing(call.from_user.id):
        bot.send_message(
            call.message.chat.id,
            "Sizda allaqachon faol e'lon bor. Yangisini qo'shishdan oldin uni /my orqali o'chiring yoki tugating.",
        )
        return

    rules_text = (
        "📋 Qoidalar:\n"
        "— Faqat xonadosh/joy qidirish uchun, butun kvartira ijarasi emas;\n"
        "— Vositachilar va maklerlar taqiqlanadi;\n"
        "— E'lon 7 kundan keyin avtomatik yashiriladi;\n"
        "— Ma'lumotlarni halol va aniq kiriting."
    )
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("✅ Davom etish, men makler emasman", callback_data="rules_ack"),
        types.InlineKeyboardButton("❌ Bekor qilish", callback_data="rules_cancel"),
    )
    bot.send_message(call.message.chat.id, rules_text, reply_markup=markup)
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data.clear()
        data["flow_step"] = AddListingStates.rules_confirm


@bot.callback_query_handler(func=lambda call: call.data in {"rules_ack", "rules_cancel"})
def handle_rules_confirm(call):
    bot.answer_callback_query(call.id)
    if call.data == "rules_cancel":
        bot.edit_message_text("Bekor qilindi.", call.message.chat.id, call.message.message_id)
        clear_draft(call.from_user.id, call.message.chat.id)
        return

    bot.edit_message_text("Qoidalar qabul qilindi.", call.message.chat.id, call.message.message_id)
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("👨 Erkak", callback_data="gender_male"),
        types.InlineKeyboardButton("👩 Ayol", callback_data="gender_female"),
    )
    bot.send_message(call.message.chat.id, "Jinsingiz:", reply_markup=markup)
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data["flow_step"] = AddListingStates.gender_author


@bot.callback_query_handler(func=lambda call: call.data.startswith("gender_"))
def handle_gender_author(call):
    gender = call.data.split("_", 1)[1]
    if gender not in {"male", "female"}:
        bot.answer_callback_query(call.id, "Noto'g'ri tanlov")
        return
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data["listing_type"] = "offer"
        data["author_gender"] = gender
        data["flow_step"] = AddListingStates.location
    bot.answer_callback_query(call.id)
    bot.edit_message_text(f"Jins: {gender_label(gender)}", call.message.chat.id, call.message.message_id)
    location_markup = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    location_markup.add(types.KeyboardButton("Lokatsiyani yuborish", request_location=True))
    bot.send_message(call.message.chat.id, "Uy joylashgan taxminiy lokatsiyani yuboring.", reply_markup=location_markup)


@bot.message_handler(content_types=["location"])
def handle_location(message):
    if current_flow_step(message.from_user.id, message.chat.id) != AddListingStates.location:
        bot.reply_to(
            message,
            "E'lon joylashtirish uchun avval /add buyrug'ini yuboring va \"📢 E'lon joylashtirish\" tugmasini bosing.",
        )
        return

    try:
        detected_district = detect_district(message.location.latitude, message.location.longitude)
        with draft_data(message.from_user.id, message.chat.id) as data:
            data.setdefault("listing_type", "offer")
            data.setdefault("author_gender", None)
            data["district"] = detected_district
            data["lat"], data["lng"] = message.location.latitude, message.location.longitude
            data["flow_step"] = AddListingStates.university

        buttons = [types.InlineKeyboardButton(uni, callback_data=f"uni_{uni}") for uni in UNIVERSITIES]
        bot.send_message(
            message.chat.id,
            f"Lokatsiya saqlandi. Tuman: {detected_district}.",
            reply_markup=types.ReplyKeyboardRemove(),
        )
        bot.send_message(
            message.chat.id,
            "Universitetni tanlang:",
            reply_markup=chunked_markup(buttons, row_width=2),
        )
    except Exception:
        print(f"ERROR in handle_location: {traceback.format_exc()}")
        bot.reply_to(message, "Xatolik yuz berdi. Iltimos, qayta urinib ko'ring.")


@bot.message_handler(func=lambda message: step_of(message) == AddListingStates.location, content_types=["text"])
def handle_location_text(message):
    bot.reply_to(message, "Iltimos, Telegram lokatsiya tugmasi orqali joylashuvni yuboring.")


@bot.callback_query_handler(func=lambda call: call.data.startswith("uni_"))
def handle_university(call):
    uni = call.data.split("_", 1)[1]
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data["university"] = uni
        data["flow_step"] = AddListingStates.housing_type
    bot.answer_callback_query(call.id)
    bot.edit_message_text(f"Universitet: {uni}", call.message.chat.id, call.message.message_id)
    buttons = [types.InlineKeyboardButton(opt, callback_data=f"house_{opt}") for opt in HOUSING_TYPES]
    bot.send_message(call.message.chat.id, "Uy turini tanlang:", reply_markup=chunked_markup(buttons, row_width=2))


@bot.callback_query_handler(func=lambda call: call.data.startswith("house_"))
def handle_housing_type(call):
    h_type = call.data.split("_", 1)[1]
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data["housing_type"] = h_type
        data["flow_step"] = AddListingStates.room_count
    bot.answer_callback_query(call.id)
    bot.edit_message_text(f"Uy turi: {h_type}", call.message.chat.id, call.message.message_id)
    bot.send_message(call.message.chat.id, "Nechta xona? Masalan: 2")


@bot.message_handler(func=lambda message: step_of(message) == AddListingStates.room_count, is_digit=True)
def handle_room_count(message):
    room_count = int(message.text)
    if room_count < 1 or room_count > 10:
        bot.reply_to(message, "Xona soni 1 dan 10 gacha bo'lishi kerak.")
        return
    with draft_data(message.from_user.id, message.chat.id) as data:
        data["room_count"] = room_count
        data["flow_step"] = AddListingStates.price
    bot.send_message(message.chat.id, "Bir kishi uchun oylik narxni yozing (so'mda). Masalan: 900000")


@bot.message_handler(func=lambda message: step_of(message) == AddListingStates.room_count, content_types=["text"])
def handle_room_count_invalid(message):
    bot.reply_to(message, "Xona sonini faqat raqam bilan yozing. Masalan: 2")


@bot.message_handler(func=lambda message: step_of(message) == AddListingStates.price, is_digit=True)
def handle_price(message):
    price = int(message.text)
    # Same range as the site and the API (backend.catalogs).
    if price < PRICE_MIN or price > PRICE_MAX:
        bot.reply_to(message, f"Narx {format_price(PRICE_MIN)} dan {format_price(PRICE_MAX)} so'mgacha bo'lishi kerak.")
        return
    with draft_data(message.from_user.id, message.chat.id) as data:
        data["price"] = price
        data["flow_step"] = AddListingStates.roommates_needed

    markup = types.InlineKeyboardMarkup(row_width=3)
    markup.add(
        types.InlineKeyboardButton("1", callback_data="room_1"),
        types.InlineKeyboardButton("2", callback_data="room_2"),
        types.InlineKeyboardButton("3+", callback_data="room_3"),
    )
    bot.send_message(message.chat.id, "Nechta xonadosh kerak?", reply_markup=markup)


@bot.message_handler(func=lambda message: step_of(message) == AddListingStates.price, content_types=["text"])
def handle_price_invalid(message):
    bot.reply_to(message, "Narxni faqat raqam bilan yozing. Masalan: 900000")


@bot.callback_query_handler(func=lambda call: call.data.startswith("room_"))
def handle_roommates(call):
    needed = call.data.split("_", 1)[1]
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data["needed"] = needed
        data["flow_step"] = AddListingStates.preferred_gender
    markup = types.InlineKeyboardMarkup(row_width=3)
    markup.add(
        types.InlineKeyboardButton("👨 Erkak", callback_data="pref_male"),
        types.InlineKeyboardButton("👩 Ayol", callback_data="pref_female"),
        types.InlineKeyboardButton("🤷 Farqi yo'q", callback_data="pref_any"),
    )
    bot.answer_callback_query(call.id)
    bot.edit_message_text("Qanday xonadosh qidiryapsiz?", call.message.chat.id, call.message.message_id, reply_markup=markup)


@bot.callback_query_handler(func=lambda call: call.data.startswith("pref_"))
def handle_preferred_gender(call):
    pref = call.data.split("_", 1)[1]
    if pref not in {"male", "female", "any"}:
        bot.answer_callback_query(call.id, "Noto'g'ri tanlov")
        return
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data["preferred_gender"] = pref
        data["amenities"] = []
        data["flow_step"] = AddListingStates.amenities
    bot.answer_callback_query(call.id)
    bot.edit_message_text("Qulayliklarni tanlang:", call.message.chat.id, call.message.message_id, reply_markup=amenities_markup("amenity"))


@bot.callback_query_handler(func=lambda call: call.data.startswith("amenity_"))
def handle_amenities(call):
    value = call.data.split("_", 1)[1]
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        if value == "done":
            bot.answer_callback_query(call.id)
            labels = [AMENITY_LABELS.get(key, key) for key in data.get("amenities", [])]
            data["flow_step"] = AddListingStates.description
            text = "Qulayliklar saqlandi"
            if labels:
                text += ": " + ", ".join(labels)
            bot.edit_message_text(text, call.message.chat.id, call.message.message_id)
            bot.send_message(call.message.chat.id, "Qisqacha tavsif yozing yoki /skip yuboring.")
            return
        if value not in AMENITY_LABELS:
            bot.answer_callback_query(call.id, "Noto'g'ri tanlov")
            return
        amenities = data.setdefault("amenities", [])
        if value in amenities:
            amenities.remove(value)
            bot.answer_callback_query(call.id, f"O'chirildi: {AMENITY_LABELS[value]}")
        else:
            amenities.append(value)
            bot.answer_callback_query(call.id, f"Qo'shildi: {AMENITY_LABELS[value]}")


@bot.message_handler(func=lambda message: step_of(message) == AddListingStates.description, content_types=["text"])
def handle_description(message):
    text = (message.text or "").strip()
    if text.startswith("/") and text.lower() != "/skip":
        bot.reply_to(message, "Qisqacha tavsif yozing yoki /skip yuboring. /cancel — bekor qilish.")
        return
    with draft_data(message.from_user.id, message.chat.id) as data:
        data["description"] = None if text.lower() == "/skip" else text[:1000]
        data["flow_step"] = AddListingStates.phone_visibility

    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("✅ Ha, telefon ko'rinsin", callback_data="phone_yes"),
        types.InlineKeyboardButton("❌ Yo'q, faqat Telegram", callback_data="phone_no"),
    )
    bot.send_message(message.chat.id, "Telefon raqamingizni ko'rsatishni xohlaysizmi?", reply_markup=markup)


@bot.callback_query_handler(func=lambda call: call.data.startswith("phone_"))
def handle_phone_visibility(call):
    bot.answer_callback_query(call.id)
    if call.data == "phone_no":
        if not call.from_user.username:
            bot.send_message(call.message.chat.id,"Telegram username yo'q. Telefon ko'rsatishni tanlang yoki Telegram sozlamalarida username qo'shing.")
            return
        with draft_data(call.from_user.id, call.message.chat.id) as data:
            data["phone"] = None
            data["photos"] = []
            data["flow_step"] = AddListingStates.photos
        bot.edit_message_text("Yaxshi, faqat Telegram orqali bog'lanishadi.", call.message.chat.id, call.message.message_id)
        bot.send_message(call.message.chat.id, "Rasmlarni yuboring (5 tagacha). Tugatgach /done yozing.")
        return

    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data["flow_step"] = AddListingStates.phone
    bot.edit_message_text("Siz telefon raqamingizni ko'rsatishni tanladingiz.", call.message.chat.id, call.message.message_id)
    contact_markup = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
    contact_markup.add(types.KeyboardButton("Kontaktni yuborish", request_contact=True))
    bot.send_message(
        call.message.chat.id,
        "Pastdagi tugma orqali telefon raqamingizni yuboring.",
        reply_markup=contact_markup,
    )


@bot.message_handler(func=lambda message: step_of(message) == AddListingStates.phone, content_types=["contact"])
def handle_phone_contact(message):
    contact = message.contact
    if contact.user_id and contact.user_id != message.from_user.id:
        bot.reply_to(message, "Iltimos, faqat o'zingizning kontaktingizni yuboring.")
        return

    phone = contact.phone_number or ""
    if phone and not phone.startswith("+"):
        phone = f"+{phone}"
    try:
        phone = normalize_phone(phone)
    except ListingServiceError as exc:
        bot.reply_to(message, exc.message)
        return

    with draft_data(message.from_user.id, message.chat.id) as data:
        data["phone"] = phone
        data["photos"] = []
        data["flow_step"] = AddListingStates.photos
    bot.send_message(
        message.chat.id,
        "Raqam saqlandi. Rasmlarni yuboring (5 tagacha). Tugatgach /done yozing.",
        reply_markup=types.ReplyKeyboardRemove(),
    )


@bot.message_handler(func=lambda message: step_of(message) == AddListingStates.phone, content_types=["text"])
def handle_phone(message):
    try:
        phone = normalize_phone(message.text)
    except ListingServiceError as exc:
        bot.reply_to(message, exc.message)
        return
    with draft_data(message.from_user.id, message.chat.id) as data:
        data["phone"] = phone
        data["photos"] = []
        data["flow_step"] = AddListingStates.photos
    bot.send_message(
        message.chat.id,
        "Rasmlarni yuboring (5 tagacha). Tugatgach /done yozing.",
        reply_markup=types.ReplyKeyboardRemove(),
    )


@bot.message_handler(func=lambda message: step_of(message) == AddListingStates.photos, content_types=["photo"])
def handle_photos(message):
    with draft_data(message.from_user.id, message.chat.id) as data:
        photos = data.setdefault("photos", [])
        if len(photos) < 5:
            file_id = message.photo[-1].file_id
            photos.append(file_id)
            bot.reply_to(message, f"Rasm qo'shildi: {len(photos)}/5. Tugatish uchun /done yuboring.")
        else:
            bot.reply_to(message, "5 ta rasm limiti to'ldi. Tugatish uchun /done yuboring.")


REQUIRED_LISTING_FIELDS = {
    "author_gender": "jins",
    "district": "tuman",
    "lat": "lokatsiya",
    "lng": "lokatsiya",
    "university": "universitet",
    "housing_type": "uy turi",
    "room_count": "xona soni",
    "price": "narx",
    "needed": "xonadosh soni",
    "preferred_gender": "xonadosh jinsi",
}


def missing_listing_fields(data):
    missing = []
    for key, label in REQUIRED_LISTING_FIELDS.items():
        if data.get(key) in (None, "", []):
            missing.append(label)
    return sorted(set(missing))


@bot.message_handler(content_types=["text"], func=lambda message: step_of(message) == AddListingStates.photos and (message.text or "").strip().lower() == "/done")
def confirm_listing(message):
    missing = []
    with draft_data(message.from_user.id, message.chat.id) as data:
        data["flow_step"] = AddListingStates.confirm
        missing = missing_listing_fields(data)
        if not missing:
            amenities = [AMENITY_LABELS.get(key, key) for key in data.get("amenities", [])]
            phone_status = "ko'rsatiladi" if data.get("phone") else "faqat Telegram"
            summary = (
                "📌 E'lonni tekshiring:\n\n"
                f"🏠 Uy turi: {data.get('housing_type') or '-'}\n"
                f"📍 Tuman: {data.get('district') or '-'}\n"
                f"🎓 Universitet: {data.get('university') or '-'}\n"
                f"🚪 Xonalar: {data.get('room_count') or '-'}\n"
                f"💰 Narx: {format_price(data.get('price'))} so'm/kishi\n"
                f"👥 Kerak: {data.get('needed') or '-'} kishi\n"
                f"🧑 Siz: {gender_label(data.get('author_gender'))}\n"
                f"🤝 Xonadosh: {gender_label(data.get('preferred_gender'))}\n"
                f"☎️ Telefon: {phone_status}\n"
                f"✨ Qulayliklar: {', '.join(amenities) if amenities else '-'}\n"
                f"📝 Tavsif: {data.get('description') or '-'}\n"
                f"🖼 Rasmlar: {len(data.get('photos', []))}"
            )
    if missing:
        clear_draft(message.from_user.id, message.chat.id)
        bot.send_message(
            message.chat.id,
            "E'lon ma'lumotlari to'liq saqlanmadi. Iltimos, /add orqali qayta boshlang.",
            reply_markup=main_menu_markup(),
        )
        return
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("✅ Joylashtirish", callback_data="confirm_yes"),
        types.InlineKeyboardButton("❌ Bekor qilish", callback_data="confirm_no"),
    )
    bot.send_message(message.chat.id, summary, reply_markup=markup)


@bot.callback_query_handler(func=lambda call: call.data.startswith("confirm_"))
def handle_confirm(call):
    bot.answer_callback_query(call.id)
    if call.data == "confirm_yes":
        try:
            created = save_listing_to_db(call.from_user.id, call.message.chat.id, call.from_user.username)
        except ListingServiceError as exc:
            bot.send_message(call.message.chat.id,exc.message)
            return
        except Exception:
            print(f"ERROR in save_listing_to_db: {traceback.format_exc()}")
            bot.send_message(call.message.chat.id, "E'lonni saqlashda xatolik yuz berdi. Iltimos, qayta urinib ko'ring.")
            return
        label="E’lon tekshiruvga yuborildi" if created["status"]=="hidden_pending_review" else "E’lon joylashtirildi"
        bot.edit_message_text(f"{label}. ID: {created['listing_id']}", call.message.chat.id, call.message.message_id)
        clear_draft(call.from_user.id, call.message.chat.id)
    else:
        bot.edit_message_text("E'lon yaratish bekor qilindi.", call.message.chat.id, call.message.message_id)
        clear_draft(call.from_user.id, call.message.chat.id)


def save_listing_to_db(user_id,chat_id,username=None):
    with draft_data(user_id,chat_id) as data:
        if missing_listing_fields(data):
            raise ListingServiceError('E’lon ma’lumotlari to‘liq emas.')
        photos=[]
        for file_id in data.get('photos',[]):
            info=bot.get_file(file_id)
            if info.file_size and info.file_size>5*1024*1024:
                raise ListingServiceError('Rasm 5 MB dan katta',413)
            photos.append(bot.download_file(info.file_path))
        payload={key:data.get(key) for key in ('university','district','housing_type','description','room_count','author_gender','preferred_gender','lat','lng','price')}
        payload.update(phone_number=data.get('phone'),people_needed=data.get('needed'),**{column:key in data.get('amenities',[]) for key,_,column in AMENITIES})
        conn=get_db();created=None;committed=False
        try:
            cursor=conn.cursor()
            user=cursor.execute('SELECT * FROM users WHERE telegram_user_id=?',(user_id,)).fetchone()
            created=create_offer_listing(cursor,user,payload,photos,UPLOAD_DIR,get_listing_photo_column(cursor))
            conn.commit();committed=True
            return created
        except Exception:
            conn.rollback();raise
        finally:
            if created and not committed:
                for key in created['photo_keys']:delete_photo(key,UPLOAD_DIR)
            conn.close()



@bot.callback_query_handler(func=lambda call: call.data == "type_seek")
def handle_type_seek(call):
    bot.answer_callback_query(call.id)
    bot.edit_message_text("🔍 Mavjud e'lonlar orasidan qidiramiz.", call.message.chat.id, call.message.message_id)
    markup = types.InlineKeyboardMarkup(row_width=1)
    markup.add(
        types.InlineKeyboardButton("🌐 Saytda qidirish", url=f"{SITE_URL}/xarita?listing_type=offer"),
        types.InlineKeyboardButton("🤖 Botda davom etish", callback_data="seek_in_bot"),
    )
    bot.send_message(call.message.chat.id, "Qanday qidirishni xohlaysiz?", reply_markup=markup)


@bot.callback_query_handler(func=lambda call: call.data == "seek_in_bot")
def handle_seek_in_bot(call):
    bot.answer_callback_query(call.id)
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data.clear()
        data["flow_step"] = SearchStates.gender_author
    markup = types.InlineKeyboardMarkup(row_width=2)
    markup.add(
        types.InlineKeyboardButton("👨 Erkak", callback_data="sgender_male"),
        types.InlineKeyboardButton("👩 Ayol", callback_data="sgender_female"),
    )
    bot.send_message(call.message.chat.id, "Jinsingiz:", reply_markup=markup)


@bot.callback_query_handler(func=lambda call: call.data.startswith("sgender_"))
def handle_search_gender(call):
    gender = call.data.split("_", 1)[1]
    if gender not in {"male", "female"}:
        bot.answer_callback_query(call.id, "Noto'g'ri tanlov")
        return
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data["s_gender"] = gender
        data["flow_step"] = SearchStates.preferred_gender
    bot.answer_callback_query(call.id)
    markup = types.InlineKeyboardMarkup(row_width=3)
    markup.add(
        types.InlineKeyboardButton("👨 Erkak", callback_data="spref_male"),
        types.InlineKeyboardButton("👩 Ayol", callback_data="spref_female"),
        types.InlineKeyboardButton("🤷 Farqi yo'q", callback_data="spref_any"),
    )
    bot.edit_message_text("Qanday xonadosh/uy egasini qidiryapsiz?", call.message.chat.id, call.message.message_id, reply_markup=markup)


@bot.callback_query_handler(func=lambda call: call.data.startswith("spref_"))
def handle_search_preferred_gender(call):
    pref = call.data.split("_", 1)[1]
    if pref not in {"male", "female", "any"}:
        bot.answer_callback_query(call.id, "Noto'g'ri tanlov")
        return
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data["s_preferred_gender"] = pref
        data["flow_step"] = SearchStates.price_min
    bot.answer_callback_query(call.id)
    bot.edit_message_text("Minimal narxni yozing yoki /skip yuboring:", call.message.chat.id, call.message.message_id)


@bot.message_handler(func=lambda message: step_of(message) == SearchStates.price_min, content_types=["text"])
def handle_search_price_min(message):
    value, error = parse_optional_price(message.text)
    if error:
        bot.reply_to(message, error)
        return
    with draft_data(message.from_user.id, message.chat.id) as data:
        data["s_price_min"] = value
        data["flow_step"] = SearchStates.price_max
    bot.send_message(message.chat.id, "Maksimal narxni yozing yoki /skip yuboring:")


@bot.message_handler(func=lambda message: step_of(message) == SearchStates.price_max, content_types=["text"])
def handle_search_price_max(message):
    value, error = parse_optional_price(message.text)
    if error:
        bot.reply_to(message, error)
        return
    with draft_data(message.from_user.id, message.chat.id) as data:
        price_min = data.get("s_price_min")
        if price_min is not None and value is not None and value < price_min:
            bot.reply_to(message, "Maksimal narx minimal narxdan kichik bo'lmasligi kerak.")
            return
        data["s_price_max"] = value
        data["s_amenities"] = []
        data["flow_step"] = SearchStates.amenities
    bot.send_message(
        message.chat.id,
        "Qanday qulayliklar muhim? Bir nechtasini tanlashingiz mumkin.",
        reply_markup=amenities_markup("samenity"),
    )


@bot.callback_query_handler(func=lambda call: call.data.startswith("samenity_"))
def handle_search_amenities(call):
    value = call.data.split("_", 1)[1]
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        if value == "done":
            bot.answer_callback_query(call.id)
            markup = types.InlineKeyboardMarkup(row_width=1)
            markup.add(
                types.InlineKeyboardButton("🏙 Butun Toshkent", callback_data="sloc_all"),
                types.InlineKeyboardButton("📍 Aniq tumanni tanlash", callback_data="sloc_district"),
            )
            bot.edit_message_text("Qulayliklar saqlandi.", call.message.chat.id, call.message.message_id)
            bot.send_message(call.message.chat.id, "Qayerdan qidiramiz?", reply_markup=markup)
            data["flow_step"] = SearchStates.location_choice
            return
        if value not in AMENITY_LABELS:
            bot.answer_callback_query(call.id, "Noto'g'ri tanlov")
            return
        amenities = data.setdefault("s_amenities", [])
        if value in amenities:
            amenities.remove(value)
            bot.answer_callback_query(call.id, f"O'chirildi: {AMENITY_LABELS[value]}")
        else:
            amenities.append(value)
            bot.answer_callback_query(call.id, f"Qo'shildi: {AMENITY_LABELS[value]}")


@bot.callback_query_handler(func=lambda call: call.data in {"sloc_all", "sloc_district"})
def handle_search_location_choice(call):
    bot.answer_callback_query(call.id)
    if call.data == "sloc_all":
        with draft_data(call.from_user.id, call.message.chat.id) as data:
            data["s_district"] = None
            data["flow_step"] = "search_results"
        bot.edit_message_text("Butun Toshkent bo'yicha qidirilmoqda...", call.message.chat.id, call.message.message_id)
        run_search_and_reply(call.from_user.id, call.message.chat.id)
        return
    bot.edit_message_text("Tumanni tanlang:", call.message.chat.id, call.message.message_id, reply_markup=districts_markup("sdist"))
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data["flow_step"] = SearchStates.district


@bot.callback_query_handler(func=lambda call: call.data.startswith("sdist_"))
def handle_search_district(call):
    district = call.data.split("_", 1)[1]
    with draft_data(call.from_user.id, call.message.chat.id) as data:
        data["s_district"] = district
        data["flow_step"] = "search_results"
    bot.answer_callback_query(call.id)
    bot.edit_message_text(f"Tuman: {district}. Qidirilmoqda...", call.message.chat.id, call.message.message_id)
    run_search_and_reply(call.from_user.id, call.message.chat.id)


def run_search_and_reply(user_id, chat_id):
    with draft_data(user_id, chat_id) as data:
        filters = bot_filters(data)

    try:
        query, params = search_clause(filters, prefix='')
        save_search_preferences(user_id, filters)
        conn = get_db()
        try:
            results = conn.execute('SELECT * FROM listings WHERE ' + query + f' ORDER BY created_at DESC,id DESC LIMIT {SEARCH_LIMIT}', params).fetchall()
        finally:
            conn.close()
    except ListingServiceError as exc:
        clear_draft(user_id, chat_id)
        bot.send_message(chat_id, f"Qidiruv shartlari noto'g'ri: {exc.message}. /add orqali qayta boshlang.", reply_markup=main_menu_markup())
        return
    except Exception:
        print(f"ERROR in run_search_and_reply: {traceback.format_exc()}")
        bot.send_message(chat_id, "Qidiruvda xatolik yuz berdi. Iltimos, qayta urinib ko'ring.", reply_markup=main_menu_markup())
        return

    if not results:
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("🗺 Xaritada ko'rish", url=f"{SITE_URL}/xarita?listing_type=offer"))
        bot.send_message(
            chat_id,
            "Hozircha mos e'lon topilmadi. Qidiruv shartlaringizni saqlab qo'ydim: mos kvartira chiqsa Telegram orqali xabar beraman.",
            reply_markup=markup,
        )
        clear_draft(user_id, chat_id)
        return

    shown = results[:MAX_INLINE_RESULTS]
    if len(results) > len(shown):
        found = f"{len(results)}+" if len(results) >= SEARCH_LIMIT else str(len(results))
        bot.send_message(chat_id, f"{found} ta mos e'lon topildi. Eng yangi {len(shown)} tasi quyida, qolganlari xaritada. Qidiruv saqlandi: yangi mos e’lon uchun xabar yuboramiz.")
    else:
        bot.send_message(chat_id, f"{len(results)} ta mos e'lon topildi. Qidiruv saqlandi: yangi mos e’lon uchun xabar yuboramiz.")
    for row in shown:
        text = (
            f"💰 {format_price(row['price_per_person'])} so'm/kishi\n"
            f"📍 {row['district'] or '-'}, {row['university'] or '-'}\n"
            f"🏠 {row['housing_type'] or '-'}, {row['room_count'] or '-'} xona\n"
            f"🤝 Xonadosh: {gender_label(row['preferred_gender'])}\n"
            f"📝 {row['description'] or '-'}"
        )
        if row["phone_number"]:
            text += f"\n☎️ Tel: {row['phone_number']}"
        markup = types.InlineKeyboardMarkup(row_width=1)
        username = (row["telegram_username"] or "").lstrip("@")
        if username:
            markup.add(types.InlineKeyboardButton("💬 Telegram orqali yozish", url=f"https://t.me/{username}"))
        markup.add(types.InlineKeyboardButton("🗺 Saytda ochish", url=f"{SITE_URL}/xarita?listing={row['id']}"))
        bot.send_message(chat_id, text, reply_markup=markup)

    if len(results) > len(shown):
        markup = types.InlineKeyboardMarkup()
        markup.add(types.InlineKeyboardButton("🗺 Hammasini xaritada ko'rish", url=f"{SITE_URL}/xarita?listing_type=offer"))
        bot.send_message(chat_id, "Qolgan e'lonlarni xaritada ko'ring.", reply_markup=markup)

    clear_draft(user_id, chat_id)


@bot.callback_query_handler(func=lambda call:call.data.startswith(('del_','ext_','delok_','delno_')))
def handle_manage_listing(call):
    action,listing_id=call.data.split('_',1)
    if not listing_id.isdigit():
        bot.answer_callback_query(call.id,"Noto'g'ri tanlov");return
    if action=='del':
        # Removal cannot be undone (a removed listing cannot be extended), so ask first.
        if not owns_listing(int(listing_id),call.from_user.id):
            bot.answer_callback_query(call.id,'E‘lon topilmadi',show_alert=True);return
        bot.answer_callback_query(call.id)
        markup=types.InlineKeyboardMarkup(row_width=2)
        markup.add(types.InlineKeyboardButton("✅ Ha, o'chirish",callback_data=f'delok_{listing_id}'),types.InlineKeyboardButton('❌ Yo‘q',callback_data=f'delno_{listing_id}'))
        bot.edit_message_text(f"E'lon {listing_id} o'chirilsinmi? Uni qayta tiklab bo'lmaydi.",call.message.chat.id,call.message.message_id,reply_markup=markup)
        return
    if action=='delno':
        bot.answer_callback_query(call.id)
        bot.edit_message_text(f"E'lon {listing_id}: o'chirish bekor qilindi.",call.message.chat.id,call.message.message_id,reply_markup=manage_markup(listing_id))
        return
    conn=get_db()
    try:
        status=manage_listing(conn.cursor(),int(listing_id),call.from_user.id,'remove' if action=='delok' else 'extend')
        conn.commit();bot.answer_callback_query(call.id,'Yangilandi.')
        bot.edit_message_text('O‘chirildi.' if status=='removed' else 'E’lon yangilandi.',call.message.chat.id,call.message.message_id)
    except ListingServiceError as exc:
        conn.rollback();bot.answer_callback_query(call.id,exc.message,show_alert=True)
    except Exception:
        conn.rollback();traceback.print_exc();bot.answer_callback_query(call.id,'Saqlab bo‘lmadi. Qayta urinib ko‘ring.',show_alert=True)
    finally:
        conn.close()



def current_flow_step(user_id, chat_id):
    with draft_data(user_id, chat_id) as data:
        return data.get("flow_step")


_NO_STEP = object()


def step_of(message):
    """Flow step for handler filters, read once per update.

    telebot evaluates every handler filter in turn; without the cache each incoming
    message opened a dozen database connections (and Postgres advisory locks)."""
    step = getattr(message, '_sigamiz_flow_step', _NO_STEP)
    if step is _NO_STEP:
        step = current_flow_step(message.from_user.id, message.chat.id)
        try:
            message._sigamiz_flow_step = step
        except AttributeError:
            pass
    return step


@bot.message_handler(content_types=["photo"])
def route_photo_by_flow_step(message):
    if step_of(message) == "photos":
        handle_photos(message)


@bot.message_handler(content_types=["document"])
def route_document_by_flow_step(message):
    if step_of(message) == "photos":
        bot.reply_to(message, "Iltimos, rasmni fayl emas, Telegram photo sifatida yuboring yoki /done yozing.")


@bot.message_handler(content_types=["text"])
def route_text_by_flow_step(message):
    text = (message.text or "").strip()
    with draft_data(message.from_user.id,message.chat.id) as data:
        token=data.get('web_login_token')
    if token and not text.startswith('/'):
        conn=get_db()
        try:
            cursor=conn.cursor()
            ok=len(text)==6 and text.isdigit() and approve_challenge(cursor,token,text,message.from_user.id)
            still_open=not ok and challenge_open(cursor,token)
            conn.commit()
        finally:
            conn.close()
        if ok:
            finish_web_login(message.from_user.id,message.chat.id)
            bot.reply_to(message,'Kirish tasdiqlandi. Saytga qayting.')
        elif still_open:
            bot.reply_to(message,'Kod noto‘g‘ri. Saytda ko‘rsatilgan 6 raqamli kodni yuboring. /cancel — bekor qilish.')
        else:
            # Expired, used or exhausted challenge: release the user instead of trapping every message.
            finish_web_login(message.from_user.id,message.chat.id)
            bot.reply_to(message,'Kirish kodi eskirgan yoki urinishlar tugadi. Saytda kirishni qayta boshlang.')
        return
    if text.startswith("/") and text.lower() not in {"/skip", "/done"}:
        return

    step = current_flow_step(message.from_user.id, message.chat.id)
    if step == "location":
        bot.reply_to(message, "Iltimos, Telegram lokatsiya tugmasi orqali joylashuvni yuboring.")
        return
    if step in {"university", "housing_type", "roommates_needed", "preferred_gender", "amenities", "phone_visibility", "confirm"}:
        bot.reply_to(message, "Iltimos, yuqoridagi tugmalardan birini tanlang.")
        return
    if step in {"search_gender_author", "search_preferred_gender", "search_amenities", "search_location_choice", "search_district"}:
        bot.reply_to(message, "Iltimos, qidiruvni davom ettirish uchun tugmalardan birini tanlang.")
        return
    if step == "room_count":
        if text.isdigit():
            handle_room_count(message)
        else:
            handle_room_count_invalid(message)
        return
    if step == "price":
        if text.isdigit():
            handle_price(message)
        else:
            handle_price_invalid(message)
        return
    if step == "description":
        handle_description(message)
        return
    if step == "phone":
        handle_phone(message)
        return
    if step == "photos":
        if text.lower() == "/done":
            confirm_listing(message)
        else:
            bot.reply_to(message, "Rasm yuboring yoki tugatish uchun /done yozing.")
        return
    if step == "search_price_min":
        handle_search_price_min(message)
        return
    if step == "search_price_max":
        handle_search_price_max(message)


def run():
    if not TOKEN:raise RuntimeError('BOT_TOKEN is required')
    validate_storage()
    init_db()
    stop,worker=start_worker()
    try:bot.infinity_polling()
    finally:stop.set();worker.join(timeout=10)

if __name__=='__main__':run()
