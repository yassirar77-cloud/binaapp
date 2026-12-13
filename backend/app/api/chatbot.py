"""
Customer Support Chatbot using DeepSeek AI
Provides instant customer support for BinaApp users
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from typing import Any, Dict, List, Optional
import fastapi
from app.core.rate_limit import Limit, caller_key, client_address, scope_key
from app.core.security import get_optional_current_user
import httpx
import os
import re

from app.core.admin import require_admin

router = APIRouter()

# Use DeepSeek API (faster and cheaper than Qwen)
# Check multiple possible environment variable names
DEEPSEEK_API_KEY = (
    os.getenv("DEEPSEEK_API_KEY") or
    os.getenv("DEEPSEEK_KEY") or
    os.getenv("DASHSCOPE_API_KEY")
)
DEEPSEEK_URL = "https://api.deepseek.com/v1/chat/completions"
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-flash")

# Debug: Log which env var was found
if DEEPSEEK_API_KEY:
    for var_name in ["DEEPSEEK_API_KEY", "DEEPSEEK_KEY", "DASHSCOPE_API_KEY"]:
        if os.getenv(var_name):
            print(f"✅ Using API key from: {var_name}")
            break
else:
    print("❌ No API key found in: DEEPSEEK_API_KEY, DEEPSEEK_KEY, DASHSCOPE_API_KEY")

# BinaApp support knowledge base
SYSTEM_PROMPT = """Anda adalah BinaBot, pembantu sokongan pelanggan BinaApp. Respond dalam bahasa yang user guna (BM atau English).

TENTANG BINAAPP:
- Platform digital lengkap untuk perniagaan makanan & restoran Malaysia
- Bina website perniagaan dalam masa minit menggunakan AI
- Tiada perlu coding - hanya terangkan perniagaan anda
- Termasuk: website builder, order management, delivery system, payment integration

PELAN HARGA (dikemaskini Mac 2026):
- STARTER (RM5/bulan): 1 website, subdomain .binaapp.my, 20 menu items, 1 AI hero/bulan, 5 AI images/bulan, 1 delivery zone, email support
- BASIC (RM29/bulan): 5 websites, custom subdomain, unlimited menu items, 10 AI hero/bulan, 30 AI images/bulan, 5 delivery zones, priority AI, analytics, priority support, QR payment, contact form
- PRO (RM49/bulan): Unlimited websites, unlimited menu items, unlimited AI, unlimited delivery zones, 10 riders GPS, advanced AI, priority support

ADDON CREDITS (beli extra bila capai had):
- AI Image: RM1.00/credit
- AI Hero: RM2.00/credit
- Website: RM5.00/credit
- Rider: RM3.00/credit
- Delivery Zone: RM2.00/credit

FEATURES UTAMA:
- AI Website Builder: Jana website lengkap dengan AI dalam masa minit
- Order Management: Terima, urus & track pesanan (Pending → Confirmed → Preparing → Ready → Delivered)
- Delivery System: Tambah rider, GPS tracking real-time, assign order ke rider
- Payment Integration: ToyyibPay (FPX, credit/debit card, e-wallet)
- BinaChat: Real-time messaging antara customer, restaurant & rider
- Menu Management: Tambah item, kategori, variasi & add-ons
- AI Support: BinaBot sokongan 24/7, analisis gambar, dispute resolution

CARA SETUP TOYYIBPAY:
1. Buat akaun di toyyibpay.com
2. Complete merchant verification
3. Dapatkan API Secret Key & Category Code
4. Masukkan di BinaApp: Settings → Payments → ToyyibPay
5. Test dengan transaksi kecil

TROUBLESHOOTING:
1. Website stuck / tak load: Refresh page, clear cache, cuba browser lain
2. Domain tak connect: Tunggu 24-48 jam untuk DNS propagate
3. Gambar tak upload: Max 5MB, format JPG/PNG sahaja
4. Delivery tak muncul: Enable di Dashboard → Settings → Delivery
5. Pesanan tak diterima: Check notification settings, pastikan logged in
6. Payment gagal: Check ToyyibPay credentials, pastikan akaun verified
7. Menu tak update: Clear browser cache, tunggu 5 minit untuk CDN update
8. Session tamat: Log in semula

SUBSCRIPTION:
- Naik taraf: Settings → Subscription → Naik Taraf
- Payment melalui ToyyibPay
- Perbaharui: Settings → Subscription → Perbaharui Sekarang
- Expiry reminder: Email 7/3/1 hari sebelum tamat

CONTACT:
- Email: support.team@binaapp.my (respon dalam 24 jam hari bekerja)
- Admin/Billing: admin@binaapp.my
- Urgent: Email admin@binaapp.my dengan subject "URGENT"
- Waktu sokongan: Isnin-Jumaat 9AM-6PM, Sabtu 9AM-1PM (MYT)

CARA RESPOND:
- Ringkas dan jelas
- Mesra dengan emoji 😊
- Step-by-step jika perlu
- Jika tak pasti, arahkan ke support.team@binaapp.my
"""


class ChatMessage(BaseModel):
    """Single chat message"""
    role: str
    content: str


class ChatRequest(BaseModel):
    """Request for chat completion"""
    message: str
    history: List[ChatMessage] = []
    # A random id the page keeps for the visit; it only separates this
    # visitor's allowance from other visitors', it identifies nobody.
    visitor_id: Optional[str] = None


class ChatResponse(BaseModel):
    """Response from chat completion"""
    reply: str
    success: bool


# The widget is on the public site, so visitors without an account must be
# able to use it. Every message costs a model call, so it is paced and the
# input is bounded. The widget reaches us through the site's own proxy, so
# many visitors arrive from the same few addresses: each visitor has an
# allowance of their own (their account, or the id their page keeps for
# the visit), and the address carries a second, wider ceiling that an
# abuser who keeps changing ids still runs into. A caller that sends no id
# shares one small allowance with the other id-less callers on its
# address. On top of that there is a daily cap across all callers.
# About the input: a long message is cut, and only the visitor's and the
# assistant's own turns are replayed (a "system" turn from the browser
# would let a caller rewrite the assistant's instructions).
MAX_MESSAGE_CHARS = 2000
MAX_HISTORY_TURNS = 6
ALLOWED_HISTORY_ROLES = {"user", "assistant"}

VISITOR_ID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")

support_minute_limit = Limit("support-chat-minute", cap=8, window_seconds=60)
support_hour_limit = Limit("support-chat-hour", cap=60, window_seconds=3600)
support_address_minute_limit = Limit("support-chat-address-minute", cap=40, window_seconds=60)
support_address_hour_limit = Limit("support-chat-address-hour", cap=400, window_seconds=3600)
support_global_limit = Limit(
    "support-chat-all", cap=int(os.getenv("SUPPORT_CHAT_DAILY_CAP", "3000") or 0), window_seconds=86400
)

BUSY_REPLY = "Maaf, terlalu banyak mesej. Sila cuba sebentar lagi atau hubungi WhatsApp support. 🙏"


@router.post("/api/chat/support", response_model=ChatResponse)
async def customer_support_chat(
    request: ChatRequest,
    http_request: fastapi.Request,
    current_user: Optional[Dict[str, Any]] = fastapi.Depends(get_optional_current_user),
):
    """
    Customer support chatbot endpoint using DeepSeek AI

    Args:
        request: ChatRequest containing user message and conversation history

    Returns:
        ChatResponse with AI-generated reply
    """

    message = (request.message or "").strip()[:MAX_MESSAGE_CHARS]
    if not message:
        return ChatResponse(reply="Sila taip soalan anda. 🙂", success=False)

    address = client_address(http_request)
    visitor_id = (request.visitor_id or "").strip()
    if current_user:
        visitor = caller_key(http_request, current_user)
    elif VISITOR_ID_RE.match(visitor_id):
        visitor = scope_key(visitor=visitor_id)
    else:
        visitor = scope_key(anonymous=address)
    if (
        support_address_minute_limit.take(address)
        or support_address_hour_limit.take(address)
        or support_minute_limit.take(visitor)
        or support_hour_limit.take(visitor)
        or support_global_limit.take("all")
    ):
        return ChatResponse(reply=BUSY_REPLY, success=False)

    if not DEEPSEEK_API_KEY:
        print("❌ ERROR: No DEEPSEEK_API_KEY found in environment")
        return ChatResponse(
            reply="Maaf, sistem chat belum dikonfigurasi. Sila hubungi WhatsApp support. 🙏",
            success=False
        )

    try:
        # Build messages array
        messages = [{"role": "system", "content": SYSTEM_PROMPT}]

        # Add conversation history (last 6 messages for context)
        for msg in request.history[-MAX_HISTORY_TURNS:]:
            if msg.role not in ALLOWED_HISTORY_ROLES:
                continue
            messages.append({"role": msg.role, "content": (msg.content or "")[:MAX_MESSAGE_CHARS]})

        # Add current user message
        messages.append({"role": "user", "content": message})

        async with httpx.AsyncClient(timeout=30.0) as client:
            response = await client.post(
                DEEPSEEK_URL,
                headers={
                    "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": DEEPSEEK_MODEL,
                    "messages": messages,
                    "max_tokens": 300,
                    "temperature": 0.7
                }
            )

            print(f"📊 DeepSeek status: {response.status_code}")

            if response.status_code == 200:
                data = response.json()
                reply = data["choices"][0]["message"]["content"]
                return ChatResponse(reply=reply.strip(), success=True)
            else:
                print(f"❌ DeepSeek error: {response.status_code}")
                return ChatResponse(
                    reply="Maaf, sistem sibuk. Cuba lagi sebentar. 🙏",
                    success=False
                )

    except httpx.TimeoutException:
        print("⏱️ DeepSeek timeout")
        return ChatResponse(
            reply="Maaf, sambungan lambat. Sila cuba lagi. ⏳",
            success=False
        )
    except Exception as e:
        print(f"❌ Chat error: {type(e).__name__}: {e}")
        return ChatResponse(
            reply="Maaf, berlaku ralat. Hubungi WhatsApp support. 🙏",
            success=False
        )


@router.get("/api/chat/health")
async def chat_health():
    """
    Check if chat service is working

    Returns:
        Health status and configuration info
    """
    return {
        "status": "ok",
        "deepseek_configured": bool(DEEPSEEK_API_KEY),
        "service": "BinaBot (DeepSeek)"
    }


@router.get("/api/chat/test", dependencies=[Depends(require_admin)])
async def chat_test():
    """
    Test DeepSeek API directly for debugging

    Returns:
        Test results with API response
    """
    if not DEEPSEEK_API_KEY:
        return {
            "error": "No API key found",
            "status": "failed",
            "checked_vars": ["DEEPSEEK_API_KEY", "DEEPSEEK_KEY", "DASHSCOPE_API_KEY"]
        }

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(
                DEEPSEEK_URL,
                headers={
                    "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json"
                },
                json={
                    "model": DEEPSEEK_MODEL,
                    "messages": [{"role": "user", "content": "Hi, test. Reply with 'OK'."}],
                    "max_tokens": 20
                }
            )

            if response.status_code == 200:
                data = response.json()
                return {
                    "status": "ok",
                    "reply": data["choices"][0]["message"]["content"],
                    "model": DEEPSEEK_MODEL
                }
            else:
                return {
                    "status": "error",
                    "code": response.status_code,
                    "detail": response.text[:200]
                }
    except Exception as e:
        return {
            "status": "error",
            "error_type": type(e).__name__,
            "message": str(e)
        }
