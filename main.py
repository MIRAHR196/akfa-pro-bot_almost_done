import base64
import io
import numpy as np
from fastapi import FastAPI, Depends, UploadFile, File, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import func
from PIL import Image, ImageDraw
from ultralytics import YOLO

from database import Base, engine, get_db
import models

Base.metadata.create_all(bind=engine)
app = FastAPI(title="Akfa Pro API", description="Deraza va eshiklar narxi hamda AI o'lchov backend")

yolo_model = YOLO("exp-4.pt")

COLOR_NAMES = {
    1: "Oq",
    2: "Qora (Mokriy asfalt)",
    3: "Jigarrang (Yodviy)",
    4: "Oltin dub",
}


def detect_frame_color(img: Image.Image, x1: float, y1: float, x2: float, y2: float):
    try:
        crop = img.crop((int(x1), int(y1), int(x2), int(y2)))
        w, h = crop.size
        if w < 20 or h < 20:
            return None
        arr = np.array(crop)
        bw, bh = max(3, int(w * 0.12)), max(3, int(h * 0.12))
        border = np.concatenate([
            arr[:bh, :, :].reshape(-1, 3),
            arr[-bh:, :, :].reshape(-1, 3),
            arr[:, :bw, :].reshape(-1, 3),
            arr[:, -bw:, :].reshape(-1, 3),
        ], axis=0)
        r, g, b = np.median(border, axis=0)
        mx, mn = max(r, g, b), min(r, g, b)
        sat = (mx - mn) / (mx + 1e-5)

        if mx > 170 and sat < 0.22:
            code = 1
        elif sat < 0.22 and mx <= 135:
            code = 2
        elif r > b + 15:
            code = 4 if mx >= 120 else 3
        else:
            return None
        return {"code": code, "name": COLOR_NAMES[code]}
    except Exception:
        return None


class OrderRequest(BaseModel):
    customer_name: str = Field(..., min_length=2)
    phone: str = Field(..., pattern=r"^\d{9}$")
    product_type: int = Field(..., ge=1, le=4, description="1: Deraza, 2: Eshik, 3: Vitraj, 4: Fortochka")
    width: float = Field(..., gt=0)
    height: float = Field(..., gt=0)
    quantity: int = Field(default=1, ge=1, le=100)
    color: int = Field(..., ge=1, le=4)
    glass_type: int = Field(default=1, ge=1, le=3, description="1: Oddiy, 2: Tanirovka, 3: Bijr-bijr")
    mechanism: int = Field(..., ge=1, le=5)


@app.get("/")
async def home():
    return {"status": "Akfa Pro API ishlamoqda!", "docs": "/docs"}


@app.get("/orders")
async def list_orders(db: Session = Depends(get_db)):
    return db.query(models.OrderDB).order_by(models.OrderDB.id.desc()).limit(50).all()


@app.get("/stats")
async def get_stats(db: Session = Depends(get_db)):
    total_orders = db.query(func.count(models.OrderDB.id)).scalar() or 0
    total_revenue = db.query(func.sum(models.OrderDB.total_price)).scalar() or 0
    return {"total_orders": total_orders, "total_revenue_uzs": int(total_revenue)}


@app.delete("/orders/{order_id}")
async def delete_order(order_id: int, db: Session = Depends(get_db)):
    order = db.query(models.OrderDB).filter(models.OrderDB.id == order_id).first()
    if not order:
        raise HTTPException(status_code=404, detail="Bunday buyurtma topilmadi!")
    db.delete(order)
    db.commit()
    return {"status": f"#{order_id}-buyurtma bazadan o'chirildi"}


@app.post("/calculate")
async def calculate_price(order: OrderRequest, db: Session = Depends(get_db)):
    base_prices = {1: 800_000, 2: 950_000, 3: 950_000, 4: 1_000_000}
    product_names = {1: "Deraza", 2: "Eshik", 3: "Vitraj / Rom", 4: "Fortochka"}
    color_surcharges = {1: 0, 2: 200_000, 3: 250_000, 4: 300_000}
    glass_multipliers = {1: 1.0, 2: 1.15, 3: 1.20}
    glass_names = {1: "Oddiy shaffof", 2: "Tanirovka (Qora/Jigarrang)", 3: "Bijr-bijr (Naqshli)"}

    area = round(order.width * order.height, 2)
    base_rate = base_prices[order.product_type] + color_surcharges[order.color]
    unit_price = area * base_rate * glass_multipliers[order.glass_type]
    if order.mechanism == 5:
        unit_price += 150_000

    total_price = int(unit_price * order.quantity)

    db_order = models.OrderDB(
        customer_name=order.customer_name,
        phone=order.phone,
        product_type=order.product_type,
        width=order.width,
        height=order.height,
        color=order.color,
        mechanism=order.mechanism,
        total_price=float(total_price),
    )
    db.add(db_order)
    db.commit()
    db.refresh(db_order)

    return {
        "order_id": db_order.id,
        "customer": order.customer_name,
        "product": product_names[order.product_type],
        "dimensions": f"{order.width}x{order.height}",
        "quantity": order.quantity,
        "color": COLOR_NAMES[order.color],
        "glass": glass_names[order.glass_type],
        "mechanism_code": order.mechanism,
        "total_price_uzs": total_price,
    }


@app.post("/measure")
async def measure_image(file: UploadFile = File(...)):
    contents = await file.read()
    img = Image.open(io.BytesIO(contents)).convert("RGB")
    draw_img = img.copy()
    draw = ImageDraw.Draw(draw_img)

    results = yolo_model(img, conf=0.35, imgsz=1280)
    detections = []
    has_old = False
    has_empty = False
    akfa_boxes = []

    if results and len(results[0].boxes) > 0:
        for box in results[0].boxes:
            cls_id = int(box.cls[0])
            conf = float(box.conf[0])
            label = yolo_model.names[cls_id]
            x1, y1, x2, y2 = box.xyxy[0].tolist()

            # Kvadrat/keng romlarni adashib eshik deb olmaslik uchun proporsiya himoyasi
            if (y2 - y1) <= (x2 - x1) * 1.25:
                if label == "empty_door":
                    label = "empty_akfa_window"
                elif label == "akfa_door":
                    label = "akfa_window"

            detections.append({"label": label, "confidence": round(conf, 2)})

            if label in ("old_door", "old_window") and conf >= 0.75:
                has_old = True
            elif label.startswith("empty_"):
                has_empty = True
            elif label in ("akfa_door", "akfa_window", "acp_panel", "small_window"):
                akfa_boxes.append((x1, y1, x2, y2))

            box_color = "#EF4444" if "old_" in label else ("#22C55E" if label.startswith("empty_") else "#3B82F6")
            draw.rectangle([x1, y1, x2, y2], outline=box_color, width=4)
            draw.text((x1 + 4, max(4, y1 - 16)), f"{label} {int(conf * 100)}%", fill=box_color)

    detected_color = None
    if len(akfa_boxes) == 1:
        detected_color = detect_frame_color(img, *akfa_boxes[0])

    if has_old:
        site_action = "warning"
        message = (
            "🦖 O‘xo‘, dinozavrlar paytidan beri yashar ekansiz-ku! 😂\n"
            "⚠️ Iltimos, avval bu yerdan eski eshik/rom qoldiqlarini olib tashlang, "
            "keyin yangisini zo‘r qilib o‘rnatamiz!"
        )
    elif akfa_boxes:
        site_action = "akfa_detected"
        message = "✅ Akfa mahsuloti aniqlandi!"
    elif has_empty:
        site_action = "empty_detected"
        message = "✅ Joy holati juda yaxshi, toza ekan! 😊\nXo‘sh, qanday akfa yasaymiz?"
    else:
        site_action = "too_far"
        message = (
            "🦅 O‘xo‘, lochinko‘z ekansiz-ku! 😂\n"
            "Rasm biroz uzoqdan olingan ekan, aniqroq ko‘rishim uchun yaqinroqdan rasmga olib yuboring "
            "yoki quyidan mahsulot turini o‘zingiz tanlang:"
        )

    buf = io.BytesIO()
    draw_img.save(buf, format="JPEG", quality=88)
    preview_b64 = base64.b64encode(buf.getvalue()).decode("utf-8")

    return {
        "site_action": site_action,
        "message": message,
        "detections": detections,
        "detected_color": detected_color,
        "preview_b64": preview_b64,
    }