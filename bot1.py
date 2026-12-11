from aiogram.utils import token
token.validate_token = lambda t: True

import os
import asyncio
import base64
import io
import logging
import re
import time
import httpx
from PIL import Image, ImageDraw, ImageFont
from aiogram import Bot, Dispatcher, F, types
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    BufferedInputFile,
    KeyboardButton,
    ReplyKeyboardMarkup,
    ReplyKeyboardRemove,
)

logging.basicConfig(level=logging.INFO)

TOKEN = "9011171007:AAHwwJ3V_vpgVZbpzxVcV26wm18zMyGXq6M"
ADMIN_IDS = [8168508214, 861694284]  # Akangizning ID sini ham vergul bilan qo'shasiz
CARD_NUMBER = "8600 0000 0000 0000 (Akfa Pro)"

BASE_URL = f"[http://127.0.0.1](http://127.0.0.1):{os.getenv('PORT', '8000')}"
dp = Dispatcher()

ACTIVE_ORDERS: dict[int, dict] = {}
LAST_MENU_TIME: dict[int, float] = {}

STAGES = {
    "queue": ("⏳ Navbatda", "⏳ Buyurtmangiz (#{id}) ishlab chiqarish navbatiga qo‘shildi!"),
    "gathering": ("📦 Materiallar yig‘ilmoqda", "📦 Buyurtmangiz (#{id}) uchun kerakli profillar va oynalar yig‘ilmoqda!"),
    "making": ("🛠 Tayyorlanmoqda", "🛠 Ustamiz buyurtmangizni (#{id}) yig‘ishni boshladi!"),
    "delivering": ("🚚 Yetkazilmoqda", "🚚 Tayyor buyurtmangiz (#{id}) manzilingizga yo‘lga chiqdi!"),
    "installing": ("🔧 O‘rnatilmoqda", "🔧 Ustamiz joyida buyurtmangizni (#{id}) o‘rnatishni boshladi!"),
    "installed": ("✅ O‘rnatildi", "🎉 Tabriklaymiz! Buyurtmangiz (#{id}) muvaffaqiyatli o‘rnatildi. Xizmatimizdan foydalanganingiz uchun rahmat! 🤝"),
}

PROD_NAMES = {1: "Deraza", 2: "Eshik", 3: "Vitraj", 4: "Fortochka"}
PROD_EMOJI = {1: "🪟", 2: "🚪", 3: "🏢", 4: "🔲"}
COLOR_NAMES = {1: "Oq", 2: "Mokriy asfalt", 3: "Jigarrang (Yodviy)", 4: "Oltin dub"}
GLASS_NAMES = {1: "Oddiy shaffof", 2: "Tanirovka (+15%)", 3: "Bijr-bijr / Naqshli (+20%)"}
MECH_NAMES = {
    1: "O'nga ochiladi",
    2: "Chapga ochiladi",
    3: "Ichkariga o'nga",
    4: "Ichkariga chapga",
    5: "Slojniy (Maxsus)",
}

AKFA_DETECTED_MAP = {
    "akfa_door": (2, "Eshik"),
    "akfa_window": (1, "Deraza"),
    "acp_panel": (3, "Vitraj"),
    "small_window": (4, "Fortochka"),
}


class OrderState(StatesGroup):
    product_type = State()
    width = State()
    height = State()
    quantity = State()
    color = State()
    glass_type = State()
    mechanism = State()
    customer_name = State()
    phone = State()
    location = State()
    payment_receipt = State()


# --- Usta uchun avtomatik texnik chizma (Auto-Sketch) ---
def generate_sketch(
    order_id: int,
    product: str,
    w: float,
    h: float,
    qty: int,
    color: str,
    glass: str,
    mech: int,
    price: int,
    customer: str,
) -> BufferedInputFile:
    img = Image.new("RGB", (800, 560), "#F8FAFC")
    draw = ImageDraw.Draw(img)

    try:
        font_title = ImageFont.truetype("arial.ttf", 24)
        font_body = ImageFont.truetype("arial.ttf", 18)
    except Exception:
        font_title = ImageFont.load_default()
        font_body = ImageFont.load_default()

    draw.rectangle([0, 0, 800, 65], fill="#1E293B")
    draw.text((25, 18), f"AKFA PRO — TEXNIK CHIZMA #{order_id} ({product.upper()})", fill="#FACC15", font=font_title)

    max_box = 280
    scale = min(max_box / max(w, 0.1), max_box / max(h, 0.1))
    bw, bh = int(w * scale), int(h * scale)
    x0, y0 = 60 + (max_box - bw) // 2, 120 + (max_box - bh) // 2
    x1, y1 = x0 + bw, y0 + bh

    frame_fill = (
        "#E2E8F0" if "Oq" in color
        else ("#475569" if "Mokriy" in color else ("#78350F" if "Jigarrang" in color else "#B45309"))
    )
    draw.rectangle([x0, y0, x1, y1], fill=frame_fill, outline="#0F172A", width=4)
    draw.rectangle([x0 + 14, y0 + 14, x1 - 14, y1 - 14], fill="#BAE6FD", outline="#0F172A", width=2)

    if mech in (1, 3):
        draw.line([(x0 + 14, y0 + 14), (x1 - 14, (y0 + y1) // 2), (x0 + 14, y1 - 14)], fill="#0284C7", width=3)
    elif mech in (2, 4):
        draw.line([(x1 - 14, y0 + 14), (x0 + 14, (y0 + y1) // 2), (x1 - 14, y1 - 14)], fill="#0284C7", width=3)
    else:
        draw.line([(x0 + 14, y1 - 14), ((x0 + x1) // 2, y0 + 14), (x1 - 14, y1 - 14)], fill="#DC2626", width=3)

    draw.text((x0 + bw // 2 - 35, y0 - 28), f"Eni: {w} m", fill="#0F172A", font=font_body)
    draw.text((x1 + 12, y0 + bh // 2 - 10), f"Bo'yi: {h} m", fill="#0F172A", font=font_body)

    info_x = 450
    lines = [
        f"Buyurtma: #{order_id}",
        f"Mijoz: {customer}",
        f"Mahsulot: {product} ({qty} dona)",
        f"O'lcham: {w}m x {h}m",
        f"Rang: {color}",
        f"Oyna: {glass}",
        f"Mexanizm: {MECH_NAMES.get(mech, mech)}",
        f"Jami narx: {price:,} so'm".replace(",", " "),
    ]
    y_curr = 110
    for line in lines:
        draw.text((info_x, y_curr), line, fill="#1E293B", font=font_body)
        y_curr += 42

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return BufferedInputFile(buf.getvalue(), filename=f"sketch_{order_id}.png")


# --- Klaviaturalar ---
def get_product_kb(allowed_codes: list[int] | None = None) -> InlineKeyboardMarkup:
    codes = allowed_codes if allowed_codes else [1, 2, 3, 4]
    buttons = [
        InlineKeyboardButton(
            text=f"{PROD_EMOJI[c]} {c}: {PROD_NAMES[c]}",
            callback_data=f"prod:{c}",
        )
        for c in codes
    ]
    rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]
    rows.append([InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_order")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def get_qty_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="1 dona", callback_data="qty:1"),
            InlineKeyboardButton(text="2 dona", callback_data="qty:2"),
            InlineKeyboardButton(text="3 dona", callback_data="qty:3"),
        ],
        [
            InlineKeyboardButton(text="4 dona", callback_data="qty:4"),
            InlineKeyboardButton(text="5 dona", callback_data="qty:5"),
            InlineKeyboardButton(text="10 dona", callback_data="qty:10"),
        ],
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_order")],
    ])


def get_color_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⚪ Oq", callback_data="color:1"),
            InlineKeyboardButton(text="⚫ Mokriy asfalt", callback_data="color:2"),
        ],
        [
            InlineKeyboardButton(text="🟤 Jigarrang (Yodviy)", callback_data="color:3"),
            InlineKeyboardButton(text="🟡 Oltin dub", callback_data="color:4"),
        ],
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_order")],
    ])


def get_glass_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🪟 Oddiy shaffof", callback_data="glass:1")],
        [InlineKeyboardButton(text="🕶 Tanirovka (+15%)", callback_data="glass:2")],
        [InlineKeyboardButton(text="✨ Bijr-bijr / Naqshli (+20%)", callback_data="glass:3")],
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_order")],
    ])


def get_mech_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="➡️ O'nga ochiladi", callback_data="mech:1"),
            InlineKeyboardButton(text="⬅️ Chapga ochiladi", callback_data="mech:2"),
        ],
        [
            InlineKeyboardButton(text="↗️ Ichkariga o'nga", callback_data="mech:3"),
            InlineKeyboardButton(text="↖️ Ichkariga chapga", callback_data="mech:4"),
        ],
        [InlineKeyboardButton(text="🔄 Slojniy (Maxsus)", callback_data="mech:5")],
        [InlineKeyboardButton(text="❌ Bekor qilish", callback_data="cancel_order")],
    ])


def get_admin_order_kb(order_id: int, accepted: bool = False) -> InlineKeyboardMarkup:
    if not accepted:
        return InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="✅ Qabul qilish", callback_data=f"adm_accept:{order_id}"),
            InlineKeyboardButton(text="❌ Rad etish", callback_data=f"adm_reject:{order_id}"),
        ]])
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="⏳ Navbatda", callback_data=f"stage:{order_id}:queue"),
            InlineKeyboardButton(text="📦 Material", callback_data=f"stage:{order_id}:gathering"),
        ],
        [
            InlineKeyboardButton(text="🛠 Tayyorlanmoqda", callback_data=f"stage:{order_id}:making"),
            InlineKeyboardButton(text="🚚 Yetkazilmoqda", callback_data=f"stage:{order_id}:delivering"),
        ],
        [
            InlineKeyboardButton(text="🔧 O‘rnatilmoqda", callback_data=f"stage:{order_id}:installing"),
            InlineKeyboardButton(text="✅ O‘rnatildi", callback_data=f"stage:{order_id}:installed"),
        ],
    ])


def get_payment_kb(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 Karta orqali to‘lash (Chek yuborish)", callback_data=f"pay_card:{order_id}")],
        [InlineKeyboardButton(text="📆 Bo‘lib to‘lash (Nasiya)", callback_data=f"pay_installment:{order_id}")],
        [InlineKeyboardButton(text="😔 Pulim yo‘q", callback_data=f"pay_nomoney:{order_id}")],
    ])


def get_installment_kb(order_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🏦 Ishonch", callback_data=f"inst_partner:{order_id}:Ishonch")],
        [InlineKeyboardButton(text="💚 Alif Nasiya", callback_data=f"inst_partner:{order_id}:Alif Nasiya")],
        [InlineKeyboardButton(text="💜 Uzum Nasiya", callback_data=f"inst_partner:{order_id}:Uzum Nasiya")],
        [InlineKeyboardButton(text="⬅️ Orqaga", callback_data=f"pay_back:{order_id}")],
    ])


def get_new_order_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🆕 Yangi buyurtma berish", callback_data="new_order")]
    ])


# --- Asosiy komandalar ---
@dp.message(F.text == "/id")
async def cmd_id(message: types.Message):
    await message.answer(f"Sizning Telegram ID raqamingiz: <code>{message.from_user.id}</code>", parse_mode="HTML")


@dp.message(F.text == "/start")
async def cmd_start(message: types.Message, state: FSMContext):
    uid = message.from_user.id
    now = time.time()
    curr_state = await state.get_state()

    if curr_state is not None or (now - LAST_MENU_TIME.get(uid, 0)) < 30:
        await message.answer("Hoy, sekinroq! 😂 Nima, 1 ta so‘rovnoma kamlik qilyaptimi?")
        return

    await state.clear()
    LAST_MENU_TIME[uid] = now
    await state.set_state(OrderState.product_type)
    await message.answer(
        "✨ Yangi buyurtma! Mahsulot turini tanlang yoki joy rasmini yuboring:",
        reply_markup=get_product_kb(),
    )


@dp.message(F.text == "/orders")
async def cmd_orders(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("⛔ Bu buyruq faqat ustalar uchun.")
        return
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{BASE_URL}/orders", timeout=10.0)
            orders = resp.json()[:10]
        if not orders:
            await message.answer("📭 Hozircha buyurtmalar yo‘q.")
            return
        lines = ["📋 <b>Oxirgi 10 ta buyurtma:</b>\n"]
        for o in orders:
            p_name = PROD_NAMES.get(o.get("product_type"), "Mahsulot")
            price = int(o.get("total_price", 0))
            lines.append(
                f"#{o['id']} — {o['customer_name']} (+998{o['phone']}) | {p_name} "
                f"({o['width']}×{o['height']}m) — <b>{price:,} so‘m</b>".replace(",", " ")
            )
        await message.answer("\n".join(lines), parse_mode="HTML")
    except Exception as e:
        await message.answer(f"❌ Xatolik: {e}")


@dp.message(F.text == "/stats")
async def cmd_stats(message: types.Message):
    if message.from_user.id not in ADMIN_IDS:
        await message.answer("⛔ Bu buyruq faqat ustalar uchun.")
        return
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"{BASE_URL}/stats", timeout=10.0)
            data = resp.json()
        rev = int(data.get("total_revenue_uzs", 0))
        await message.answer(
            f"📊 <b>Akfa Pro Statistika:</b>\n\n"
            f"📦 Jami buyurtmalar: <b>{data.get('total_orders', 0)} ta</b>\n"
            f"💰 Umumiy aylanma: <b>{rev:,} so‘m</b>".replace(",", " "),
            parse_mode="HTML",
        )
    except Exception as e:
        await message.answer(f"❌ Xatolik: {e}")


@dp.callback_query(F.data == "new_order")
async def cb_new_order(call: types.CallbackQuery, state: FSMContext):
    uid = call.from_user.id
    now = time.time()
    curr_state = await state.get_state()

    if curr_state is not None or (now - LAST_MENU_TIME.get(uid, 0)) < 30:
        await call.answer("Hoy, sekinroq! 😂 Nima, 1 ta so‘rovnoma kamlik qilyaptimi?", show_alert=True)
        return

    await state.clear()
    LAST_MENU_TIME[uid] = now
    await state.set_state(OrderState.product_type)
    await call.message.answer(
        "✨ Yangi buyurtma! Mahsulot turini tanlang yoki rasm yuboring:",
        reply_markup=get_product_kb(),
    )
    await call.answer()


@dp.callback_query(F.data == "cancel_order")
async def cb_cancel_order(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    LAST_MENU_TIME.pop(call.from_user.id, None)
    await call.message.answer("❌ Buyurtma bekor qilindi.", reply_markup=ReplyKeyboardRemove())
    await call.answer()


# --- AI Rasm tahlili ---
@dp.message(F.photo)
async def handle_photo(message: types.Message, state: FSMContext):
    curr_state = await state.get_state()
    if curr_state == OrderState.payment_receipt.state:
        await process_payment_receipt(message, state)
        return

    wait_msg = await message.answer("🔍 Rasm tahlil qilinmoqda, biroz kuting...")
    try:
        photo = message.photo[-1]
        file_info = await message.bot.get_file(photo.file_id)
        file_bytes = await message.bot.download_file(file_info.file_path)

        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{BASE_URL}/measure",
                files={"file": ("photo.jpg", file_bytes.read(), "image/jpeg")},
                timeout=30.0,
            )
            data = resp.json()

        await wait_msg.delete()

        preview_b64 = data.get("preview_b64")
        preview_file = (
            BufferedInputFile(base64.b64decode(preview_b64), filename="preview.jpg")
            if preview_b64 else None
        )

        site_action = data.get("site_action")
        ai_message = data.get("message", "")
        detections = data.get("detections", [])
        detected_color = data.get("detected_color")

        if site_action == "warning":
            if preview_file:
                await message.answer_photo(preview_file, caption=ai_message)
            else:
                await message.answer(ai_message)
            return

        detected_items: list[tuple[int, str]] = []
        seen_codes = set()
        for d in detections:
            lbl = d.get("label")
            if lbl in AKFA_DETECTED_MAP:
                code, name = AKFA_DETECTED_MAP[lbl]
                if code not in seen_codes:
                    seen_codes.add(code)
                    detected_items.append((code, name))

        await state.clear()
        LAST_MENU_TIME[message.from_user.id] = time.time()

        if len(detected_items) == 1:
            code, name = detected_items[0]
            await state.update_data(product_type=code)
            caption = f"✅ Rasmda <b>{name}</b> aniqlandi!"
            if detected_color:
                await state.update_data(color=detected_color["code"])
                caption += f"\n🎨 Rangi: <b>{detected_color['name']}</b> deb belgilandi."

            if preview_file:
                await message.answer_photo(preview_file, caption=caption, parse_mode="HTML")
            else:
                await message.answer(caption, parse_mode="HTML")

            await state.set_state(OrderState.width)
            await message.answer("📏 Endi enini (metrda) kiriting (masalan: 1.5):")
            return

        if len(detected_items) > 1:
            names_str = ", ".join(name for _, name in detected_items)
            caption = f"🔍 Rasmda bir nechta mahsulot aniqlandi ({names_str}). Qaysi birini yasaymiz?"
            kb = get_product_kb(allowed_codes=[c for c, _ in detected_items])
            await state.set_state(OrderState.product_type)
            if preview_file:
                await message.answer_photo(preview_file, caption=caption, reply_markup=kb)
            else:
                await message.answer(caption, reply_markup=kb)
            return

        # empty_detected yoki too_far (lochinko'z) holati
        await state.set_state(OrderState.product_type)
        if preview_file:
            await message.answer_photo(preview_file, caption=ai_message, reply_markup=get_product_kb())
        else:
            await message.answer(ai_message, reply_markup=get_product_kb())

    except Exception as e:
        await wait_msg.edit_text(f"❌ Rasmni tahlil qilishda xatolik yuz berdi: {e}")


# --- Buyurtma olish bosqichlari ---
@dp.callback_query(OrderState.product_type, F.data.startswith("prod:"))
async def process_product(call: types.CallbackQuery, state: FSMContext):
    code = int(call.data.split(":")[1])
    await state.update_data(product_type=code)
    await state.set_state(OrderState.width)
    await call.message.answer("📏 Endi enini (metrda) kiriting (masalan: 1.5):")
    await call.answer()


@dp.message(OrderState.width)
async def process_width(message: types.Message, state: FSMContext):
    try:
        w = float(message.text.replace(",", ".").strip())
        if w <= 0 or w > 20:
            raise ValueError
    except Exception:
        await message.answer("⚠️ Iltimos, enini to‘g‘ri musbat sonda kiriting (masalan: 1.5):")
        return

    await state.update_data(width=w)
    await state.set_state(OrderState.height)
    await message.answer("📐 Endi bo‘yini (metrda) kiriting (masalan: 2.0):")


@dp.message(OrderState.height)
async def process_height(message: types.Message, state: FSMContext):
    try:
        h = float(message.text.replace(",", ".").strip())
        if h <= 0 or h > 20:
            raise ValueError
    except Exception:
        await message.answer("⚠️ Iltimos, bo‘yini to‘g‘ri musbat sonda kiriting (masalan: 2.0):")
        return

    await state.update_data(height=h)
    await state.set_state(OrderState.quantity)
    await message.answer("🔢 Nechta dona kerak? (Tugmani bosing yoki raqam yozing):", reply_markup=get_qty_kb())


async def _after_quantity(target_msg: types.Message, state: FSMContext, qty: int):
    await state.update_data(quantity=qty)
    data = await state.get_data()
    if data.get("color"):
        await state.set_state(OrderState.glass_type)
        await target_msg.answer("🪟 Oyna turini tanlang:", reply_markup=get_glass_kb())
    else:
        await state.set_state(OrderState.color)
        await target_msg.answer("🎨 O‘zingizga yoqqan rangni tanlang:", reply_markup=get_color_kb())


@dp.callback_query(OrderState.quantity, F.data.startswith("qty:"))
async def process_qty_cb(call: types.CallbackQuery, state: FSMContext):
    qty = int(call.data.split(":")[1])
    await _after_quantity(call.message, state, qty)
    await call.answer()


@dp.message(OrderState.quantity)
async def process_qty_msg(message: types.Message, state: FSMContext):
    try:
        qty = int(message.text.strip())
        if qty < 1 or qty > 100:
            raise ValueError
    except Exception:
        await message.answer("⚠️ 1 dan 100 gacha butun son kiriting:")
        return
    await _after_quantity(message, state, qty)


@dp.callback_query(OrderState.color, F.data.startswith("color:"))
async def process_color(call: types.CallbackQuery, state: FSMContext):
    code = int(call.data.split(":")[1])
    await state.update_data(color=code)
    await state.set_state(OrderState.glass_type)
    await call.message.answer("🪟 Oyna turini tanlang:", reply_markup=get_glass_kb())
    await call.answer()


@dp.callback_query(OrderState.glass_type, F.data.startswith("glass:"))
async def process_glass(call: types.CallbackQuery, state: FSMContext):
    code = int(call.data.split(":")[1])
    await state.update_data(glass_type=code)
    await state.set_state(OrderState.mechanism)
    await call.message.answer("⚙️ Ochilish mexanizmini tanlang:", reply_markup=get_mech_kb())
    await call.answer()


@dp.callback_query(OrderState.mechanism, F.data.startswith("mech:"))
async def process_mech(call: types.CallbackQuery, state: FSMContext):
    code = int(call.data.split(":")[1])
    await state.update_data(mechanism=code)
    await state.set_state(OrderState.customer_name)
    await call.message.answer("👤 Ism va familiyangizni kiriting:")
    await call.answer()


@dp.message(OrderState.customer_name)
async def process_name(message: types.Message, state: FSMContext):
    name = (message.text or "").strip()
    if len(name) < 2:
        await message.answer("⚠️ Ismingiz kamida 2 ta harfdan iborat bo‘lishi kerak:")
        return

    await state.update_data(customer_name=name)
    await state.set_state(OrderState.phone)
    kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Raqamni yuborish", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    await message.answer("📞 Telefon raqamingizni kiriting yoki tugmani bosing:", reply_markup=kb)


@dp.message(OrderState.phone)
async def process_phone(message: types.Message, state: FSMContext):
    raw = message.contact.phone_number if message.contact else (message.text or "")
    digits = re.sub(r"\D", "", raw)
    if len(digits) < 9:
        await message.answer("⚠️ Iltimos, 9 xonali telefon raqamingizni kiriting (masalan: 901234567):")
        return

    phone_9 = digits[-9:]
    await state.update_data(phone=phone_9)
    await state.set_state(OrderState.location)

    kb = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="📍 Lokatsiyani yuborish", request_location=True)],
            [KeyboardButton(text="⏭ O‘tkazib yuborish")],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )
    await message.answer("📍 O‘rnatish manzilini (lokatsiya) yuboring yoki o‘tkazib yuboring:", reply_markup=kb)


@dp.message(OrderState.location)
async def process_location(message: types.Message, state: FSMContext):
    lat, lon = None, None
    if message.location:
        lat, lon = message.location.latitude, message.location.longitude

    data = await state.get_data()
    payload = {
        "customer_name": data["customer_name"],
        "phone": data["phone"],
        "product_type": data["product_type"],
        "width": data["width"],
        "height": data["height"],
        "quantity": data["quantity"],
        "color": data["color"],
        "glass_type": data["glass_type"],
        "mechanism": data["mechanism"],
    }

    try:
        async with httpx.AsyncClient() as client:
            resp = await client.post(f"{BASE_URL}/calculate", json=payload, timeout=15.0)
            if resp.status_code != 200:
                await message.answer(f"❌ Buyurtmani saqlashda xatolik: {resp.status_code}", reply_markup=ReplyKeyboardRemove())
                return
            order = resp.json()
    except Exception as e:
        await message.answer(f"❌ Server bilan bog‘lanishda xatolik: {e}", reply_markup=ReplyKeyboardRemove())
        return

    order_id = order["order_id"]
    total_price = int(order["total_price_uzs"])
    prod_name = PROD_NAMES[data["product_type"]]
    color_name = COLOR_NAMES[data["color"]]
    glass_name = GLASS_NAMES[data["glass_type"]]
    mech_name = MECH_NAMES[data["mechanism"]]

    ACTIVE_ORDERS[order_id] = {
        "user_id": message.from_user.id,
        "total_price": total_price,
        "stage": "⏳ Yangi",
        "admin_msgs": [],
    }

    await state.clear()
    LAST_MENU_TIME.pop(message.from_user.id, None)

    price_fmt = f"{total_price:,}".replace(",", " ")
    await message.answer("✅ Buyurtma qabul qilindi!", reply_markup=ReplyKeyboardRemove())
    await message.answer(
        f"🎉 Buyurtmangiz <b>#{order_id}</b> muvaffaqiyatli yaratildi!\n\n"
        f"🏠 Mahsulot: {prod_name} ({data['quantity']} dona)\n"
        f"📐 O‘lcham: {data['width']}m × {data['height']}m\n"
        f"🎨 Rang: {color_name} | 🪟 Oyna: {glass_name}\n"
        f"⚙️ Mexanizm: {mech_name}\n"
        f"💰 Taxminiy jami narx: <b>{price_fmt} so‘m</b>\n\n"
        f"Tez orada ustamiz ko‘rib chiqib, tasdiqlaydi! 🤝",
        parse_mode="HTML",
        reply_markup=get_new_order_kb(),
    )

    sketch_file = generate_sketch(
        order_id=order_id,
        product=prod_name,
        w=data["width"],
        h=data["height"],
        qty=data["quantity"],
        color=color_name,
        glass=glass_name,
        mech=data["mechanism"],
        price=total_price,
        customer=data["customer_name"],
    )
    admin_caption = (
        f"🔔 <b>Yangi buyurtma #{order_id}!</b>\n"
        f"👤 Mijoz: {data['customer_name']} (+998{data['phone']})\n"
        f"🏠 {prod_name} × {data['quantity']} ({data['width']}×{data['height']}m)\n"
        f"🎨 {color_name} | 🪟 {glass_name} | ⚙️ {mech_name}\n"
        f"💰 Jami: <b>{price_fmt} so‘m</b>\n\n"
        f"📌 Holat: ⏳ Yangi"
    )

    for adm_id in ADMIN_IDS:
        try:
            sent = await message.bot.send_photo(
                adm_id,
                photo=sketch_file,
                caption=admin_caption,
                parse_mode="HTML",
                reply_markup=get_admin_order_kb(order_id, accepted=False),
            )
            ACTIVE_ORDERS[order_id]["admin_msgs"].append((adm_id, sent.message_id, admin_caption))
            if lat is not None and lon is not None:
                await message.bot.send_location(adm_id, latitude=lat, longitude=lon)
        except Exception as e:
            logging.warning(f"Admin {adm_id} ga yuborishda xato: {e}")


# --- Admin tasdiqlash va ishlab chiqarish bosqichlari ---
@dp.callback_query(F.data.startswith("adm_accept:"))
async def cb_adm_accept(call: types.CallbackQuery):
    order_id = int(call.data.split(":")[1])
    info = ACTIVE_ORDERS.get(order_id)
    if not info:
        await call.answer("Buyurtma xotiradan topilmadi.", show_alert=True)
        return

    min_prepay = int(info["total_price"] * 0.35)
    min_fmt = f"{min_prepay:,}".replace(",", " ")

    await call.message.edit_reply_markup(reply_markup=get_admin_order_kb(order_id, accepted=True))
    await call.bot.send_message(
        info["user_id"],
        f"✅ Buyurtmangiz (<b>#{order_id}</b>) ustamiz tomonidan qabul qilindi!\n"
        f"Ishni boshlash uchun kamida 35% (<b>{min_fmt} so‘m</b>) oldindan to‘lov talab qilinadi.\n\n"
        f"💳 To‘lov usulini qanday qilasiz?",
        parse_mode="HTML",
        reply_markup=get_payment_kb(order_id),
    )
    await call.answer("Tasdiqlandi!")


@dp.callback_query(F.data.startswith("adm_reject:"))
async def cb_adm_reject(call: types.CallbackQuery):
    order_id = int(call.data.split(":")[1])
    info = ACTIVE_ORDERS.get(order_id)
    await call.message.edit_reply_markup(reply_markup=None)
    if info:
        await call.bot.send_message(
            info["user_id"],
            f"❌ Kechirasiz, <b>#{order_id}</b>-buyurtmangiz rad etildi. Qo‘shimcha ma’lumot uchun admin bilan bog‘laning.",
            parse_mode="HTML",
        )
    await call.answer("Rad etildi.")


@dp.callback_query(F.data.startswith("stage:"))
async def cb_stage(call: types.CallbackQuery):
    _, order_id_str, stage_key = call.data.split(":")
    order_id = int(order_id_str)
    stage_title, user_text = STAGES[stage_key]
    info = ACTIVE_ORDERS.get(order_id)

    if call.message.caption:
        base_cap = re.sub(r"\n\n📌 Holat: .*", "", call.message.caption)
        new_cap = f"{base_cap}\n\n📌 Holat: {stage_title}"
        try:
            await call.message.edit_caption(
                caption=new_cap,
                reply_markup=get_admin_order_kb(order_id, accepted=True),
            )
        except Exception:
            pass

    if info:
        await call.bot.send_message(info["user_id"], user_text.format(id=order_id))
    await call.answer(f"Holat: {stage_title}")


# --- To'lov oqimi ---
@dp.callback_query(F.data.startswith("pay_card:"))
async def cb_pay_card(call: types.CallbackQuery, state: FSMContext):
    order_id = int(call.data.split(":")[1])
    await state.set_state(OrderState.payment_receipt)
    await state.update_data(receipt_order_id=order_id)
    await call.message.answer(
        f"💳 Karta raqamimiz:\n<code>{CARD_NUMBER}</code>\n\n"
        f"To‘lovni amalga oshirib, chek rasmini shu yerga yuboring:",
        parse_mode="HTML",
    )
    await call.answer()


@dp.message(OrderState.payment_receipt, F.photo | F.document)
async def process_payment_receipt(message: types.Message, state: FSMContext):
    data = await state.get_data()
    order_id = data.get("receipt_order_id", "?")
    await state.clear()

    await message.answer("✅ Chek qabul qilindi! Ustamiz tekshirib, ishni boshlaydi. 🤝")
    for adm_id in ADMIN_IDS:
        try:
            cap = f"🧾 <b>#{order_id}-buyurtma</b> uchun to‘lov cheki keldi!"
            if message.photo:
                await message.bot.send_photo(adm_id, message.photo[-1].file_id, caption=cap, parse_mode="HTML")
            else:
                await message.bot.send_document(adm_id, message.document.file_id, caption=cap, parse_mode="HTML")
        except Exception as e:
            logging.warning(f"Chekni adminga yuborishda xato: {e}")


@dp.callback_query(F.data.startswith("pay_installment:"))
async def cb_pay_installment(call: types.CallbackQuery):
    order_id = int(call.data.split(":")[1])
    await call.message.edit_text(
        "📆 Qaysi hamkor orqali bo‘lib to‘laysiz?",
        reply_markup=get_installment_kb(order_id),
    )
    await call.answer()


@dp.callback_query(F.data.startswith("inst_partner:"))
async def cb_inst_partner(call: types.CallbackQuery):
    _, order_id_str, partner = call.data.split(":", 2)
    order_id = int(order_id_str)
    await call.message.answer(f"📆 {partner} orqali bo‘lib to‘lash tanlandi (#{order_id})! Tez orada bog‘lanamiz. 😊")
    for adm_id in ADMIN_IDS:
        try:
            await call.bot.send_message(
                adm_id,
                f"📆 <b>#{order_id}-buyurtma:</b> mijoz <b>{partner}</b> orqali bo‘lib to‘lashni tanladi.",
                parse_mode="HTML",
            )
        except Exception:
            pass
    await call.answer()


@dp.callback_query(F.data.startswith("pay_nomoney:"))
async def cb_pay_nomoney(call: types.CallbackQuery):
    order_id = int(call.data.split(":")[1])
    info = ACTIVE_ORDERS.get(order_id)
    min_prepay = int(info["total_price"] * 0.35) if info else 0
    min_fmt = f"{min_prepay:,}".replace(",", " ")
    await call.message.answer(
        f"😔 Afsuski, eng kamida 35% (<b>{min_fmt} so‘m</b>) summani to‘lamasangiz ishni boshlay olmaymiz.\n\n"
        f"Lekin Bo‘lib to‘lash (Ishonch / Alif / Uzum) orqali rasmiylashtirishingiz mumkin! 👇",
        parse_mode="HTML",
        reply_markup=get_installment_kb(order_id),
    )
    await call.answer()


@dp.callback_query(F.data.startswith("pay_back:"))
async def cb_pay_back(call: types.CallbackQuery):
    order_id = int(call.data.split(":")[1])
    await call.message.edit_text(
        "💳 To‘lov usulini tanlang:",
        reply_markup=get_payment_kb(order_id),
    )
    await call.answer()


async def main():
    bot = Bot(token=TOKEN)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())