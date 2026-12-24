"""
AI Email Support Service for BinaApp
Uses Claude AI to automatically respond to customer support emails
"""
import re
import json
import hashlib
import httpx
from pathlib import Path
from typing import Optional, Dict, Any, List, Tuple
from datetime import datetime, timedelta
from loguru import logger
from app.core.pii import mask_email


def _sanitize_email_for_ai(email: str) -> str:
    """Hash the local part of an email so the address is not sent verbatim
    to a third-party AI provider, while keeping the domain visible so the
    model can still reason about sender context (e.g. free webmail vs.
    corporate vs. .gov.my).

    customer@gmail.com  ->  <hash:a3b8c9d1>@gmail.com

    Returns the input unchanged if it does not parse as `local@domain`.
    """
    if not email or "@" not in email:
        return email
    local, _, domain = email.partition("@")
    if not local or not domain:
        return email
    local_hash = hashlib.sha256(local.encode("utf-8")).hexdigest()[:8]
    return f"<hash:{local_hash}>@{domain}"

try:
    import anthropic
    ANTHROPIC_AVAILABLE = True
except ImportError:
    ANTHROPIC_AVAILABLE = False
    logger.warning("anthropic package not installed. AI email support will be disabled.")

from app.core.config import settings
from app.services.email_service import email_service


class AIEmailSupportService:
    """AI-powered email support service using Claude"""

    # Keywords that trigger automatic escalation
    ESCALATION_KEYWORDS = [
        "refund", "bayar balik", "pulangan wang",
        "cancel subscription", "batal langganan",
        "legal", "lawyer", "peguam", "mahkamah", "court",
        "scam", "penipuan", "fraud",
        "police", "polis", "report",
        "sue", "saman",
        "compensation", "pampasan",
        "urgent", "emergency", "kecemasan",
        "not working", "tidak berfungsi",
        "money lost", "wang hilang",
        "hack", "hacked", "digodam"
    ]

    # Category detection keywords
    CATEGORY_KEYWORDS = {
        "account": ["login", "password", "kata laluan", "akaun", "account", "register", "daftar", "email", "verification"],
        "billing": ["payment", "bayaran", "invoice", "invois", "subscription", "langganan", "charge", "caj", "refund", "toyyibpay"],
        "menu": ["menu", "item", "makanan", "food", "price", "harga", "category", "kategori", "image", "gambar"],
        "orders": ["order", "pesanan", "delivery", "penghantaran", "status", "tracking", "rider"],
        "website": ["website", "laman web", "domain", "subdomain", "design", "template", "publish"],
        "technical": ["error", "bug", "crash", "slow", "loading", "not working", "tidak berfungsi", "masalah"],
        "delivery": ["delivery", "penghantaran", "rider", "gps", "tracking", "location", "lokasi"],
        "chat": ["chat", "message", "mesej", "binachat", "conversation"],
        "partnership": ["partner", "rakan kongsi", "collaboration", "kerjasama", "b2b", "wholesale", "franchise", "francais"],
        "investment": ["invest", "pelaburan", "funding", "modal", "investor"],
        "media": ["media", "press", "interview", "wartawan", "berita"]
    }

    # Categories that require admin attention (business inquiries)
    BUSINESS_INQUIRY_CATEGORIES = ["partnership", "investment", "media"]

    def __init__(self):
        """Initialize the AI Email Support Service"""
        self.client = None
        self.knowledge_base = ""
        self.model = getattr(settings, 'ANTHROPIC_MODEL', 'claude-3-5-sonnet-20241022')
        self.enabled = getattr(settings, 'AI_EMAIL_SUPPORT_ENABLED', True)
        self.confidence_threshold = getattr(settings, 'AI_CONFIDENCE_THRESHOLD', 0.7)

        # Database config
        self.supabase_url = settings.SUPABASE_URL
        self.supabase_key = settings.SUPABASE_SERVICE_ROLE_KEY
        self.db_headers = {
            "apikey": self.supabase_key,
            "Authorization": f"Bearer {self.supabase_key}",
            "Content-Type": "application/json"
        }

        # Initialize Claude async client if available
        api_key = getattr(settings, 'ANTHROPIC_API_KEY', None)
        if ANTHROPIC_AVAILABLE and api_key:
            try:
                self.client = anthropic.AsyncAnthropic(api_key=api_key)
                logger.info("Claude AI async client initialized successfully")
            except Exception as e:
                logger.error(f"Failed to initialize Claude client: {e}")
                self.client = None

        # Load knowledge base
        self._load_knowledge_base()

    def _load_knowledge_base(self):
        """Load the support FAQ knowledge base"""
        try:
            kb_path = Path(__file__).parent.parent.parent / "knowledge_base" / "support_faq.md"
            if kb_path.exists():
                self.knowledge_base = kb_path.read_text(encoding="utf-8")
                logger.info(f"Knowledge base loaded: {len(self.knowledge_base)} characters")
            else:
                logger.warning(f"Knowledge base not found at {kb_path}")
                self.knowledge_base = ""
        except Exception as e:
            logger.error(f"Failed to load knowledge base: {e}")
            self.knowledge_base = ""

    def is_available(self) -> bool:
        """Check if AI email support is available and enabled"""
        return bool(self.client and self.enabled and self.knowledge_base)

    async def _db_insert(self, table: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Insert a record into a database table"""
        try:
            url = f"{self.supabase_url}/rest/v1/{table}"
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    url,
                    headers={**self.db_headers, "Prefer": "return=representation"},
                    json=data,
                    timeout=30.0
                )
            if response.status_code in [200, 201]:
                result = response.json()
                return result[0] if isinstance(result, list) else result
            else:
                logger.error(f"DB insert failed: {response.status_code} - {response.text}")
                return None
        except Exception as e:
            logger.error(f"DB insert error: {e}")
            return None

    async def _db_select(self, table: str, filters: Optional[Dict[str, str]] = None,
                         select: str = "*", order_by: Optional[str] = None,
                         limit: Optional[int] = None) -> List[Dict[str, Any]]:
        """Select records from a database table"""
        try:
            url = f"{self.supabase_url}/rest/v1/{table}"
            params = {"select": select}

            if filters:
                params.update(filters)
            if order_by:
                params["order"] = order_by
            if limit:
                params["limit"] = str(limit)

            async with httpx.AsyncClient() as client:
                response = await client.get(
                    url,
                    headers=self.db_headers,
                    params=params,
                    timeout=30.0
                )
            if response.status_code == 200:
                return response.json()
            else:
                logger.error(f"DB select failed: {response.status_code} - {response.text}")
                return []
        except Exception as e:
            logger.error(f"DB select error: {e}")
            return []

    async def _db_update(self, table: str, filters: Dict[str, str], data: Dict[str, Any]) -> bool:
        """Update records in a database table"""
        try:
            url = f"{self.supabase_url}/rest/v1/{table}"
            async with httpx.AsyncClient() as client:
                response = await client.patch(
                    url,
                    headers={**self.db_headers, "Prefer": "return=minimal"},
                    params=filters,
                    json=data,
                    timeout=30.0
                )
            return response.status_code in [200, 204]
        except Exception as e:
            logger.error(f"DB update error: {e}")
            return False

    async def analyze_email(self, email_content: str, subject: str, sender_email: str) -> Dict[str, Any]:
        """
        Analyze incoming email for sentiment, urgency, and category

        Returns:
            Dict with keys: sentiment, urgency, category, escalation_reasons, confidence
        """
        if not self.is_available():
            return {
                "sentiment": "neutral",
                "urgency": "normal",
                "category": "general",
                "escalation_reasons": ["AI service unavailable"],
                "confidence": 0.0,
                "should_escalate": True
            }

        # Check for escalation keywords first
        content_lower = (email_content + " " + subject).lower()
        detected_keywords = [kw for kw in self.ESCALATION_KEYWORDS if kw in content_lower]

        # Detect category based on keywords
        category = self._detect_category(content_lower)

        try:
            # Use Claude to analyze the email. We hash the local part of the
            # sender address before it leaves our infrastructure — the model
            # only needs the domain to make a useful sentiment/urgency call.
            sender_for_ai = _sanitize_email_for_ai(sender_email)
            analysis_prompt = f"""Analyze this customer support email and provide a JSON response with the following fields:
- sentiment: one of "positive", "neutral", "negative", "angry"
- urgency: one of "low", "normal", "high", "urgent"
- confidence: a number between 0 and 1 indicating how confident you are in understanding the request
- summary: a brief 1-2 sentence summary of what the customer needs

Email Subject: {subject}
Email From: {sender_for_ai}
Email Content:
{email_content}

Respond ONLY with valid JSON, no other text."""

            response = await self.client.messages.create(
                model=self.model,
                max_tokens=500,
                messages=[{"role": "user", "content": analysis_prompt}]
            )

            # Parse the response
            response_text = response.content[0].text.strip()
            # Clean up response if it has markdown code blocks
            if response_text.startswith("```"):
                response_text = re.sub(r"```json?\n?", "", response_text)
                response_text = response_text.replace("```", "").strip()

            analysis = json.loads(response_text)

            # Determine if we should escalate
            escalation_reasons = []
            should_escalate = False

            # Check confidence threshold
            confidence = float(analysis.get("confidence", 0.5))
            if confidence < self.confidence_threshold:
                escalation_reasons.append(f"Low confidence: {confidence:.2f}")
                should_escalate = True

            # Check sentiment
            sentiment = analysis.get("sentiment", "neutral")
            if sentiment in ["angry", "negative"]:
                escalation_reasons.append(f"Negative sentiment detected: {sentiment}")
                should_escalate = True

            # Check urgency
            urgency = analysis.get("urgency", "normal")
            if urgency == "urgent":
                escalation_reasons.append("Urgent request")
                should_escalate = True

            # Check escalation keywords
            if detected_keywords:
                escalation_reasons.append(f"Escalation keywords: {', '.join(detected_keywords[:5])}")
                should_escalate = True

            # Check for business inquiry categories (partnership, investment, media)
            is_business_inquiry = category in self.BUSINESS_INQUIRY_CATEGORIES
            if is_business_inquiry:
                escalation_reasons.append("Business inquiry - requires admin attention")
                should_escalate = True

            return {
                "sentiment": sentiment,
                "urgency": urgency,
                "category": category,
                "escalation_reasons": escalation_reasons,
                "confidence": confidence,
                "should_escalate": should_escalate,
                "detected_keywords": detected_keywords,
                "summary": analysis.get("summary", ""),
                "is_business_inquiry": is_business_inquiry
            }

        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse AI analysis response: {e}")
            return {
                "sentiment": "neutral",
                "urgency": "normal",
                "category": category,
                "escalation_reasons": ["Failed to analyze email"],
                "confidence": 0.3,
                "should_escalate": True,
                "detected_keywords": detected_keywords
            }
        except Exception as e:
            logger.error(f"Error analyzing email: {e}")
            return {
                "sentiment": "neutral",
                "urgency": "normal",
                "category": category,
                "escalation_reasons": [f"Analysis error: {str(e)}"],
                "confidence": 0.0,
                "should_escalate": True,
                "detected_keywords": detected_keywords
            }

    def _detect_category(self, content_lower: str) -> str:
        """Detect email category based on keywords"""
        category_scores = {}
        for category, keywords in self.CATEGORY_KEYWORDS.items():
            score = sum(1 for kw in keywords if kw in content_lower)
            if score > 0:
                category_scores[category] = score

        if category_scores:
            return max(category_scores, key=category_scores.get)
        return "general"

    async def generate_response(
        self,
        email_content: str,
        subject: str,
        sender_name: str,
        analysis: Dict[str, Any],
        conversation_history: Optional[List[Dict]] = None
    ) -> Tuple[str, float]:
        """
        Generate an AI response to the customer email

        Returns:
            Tuple of (response_text, confidence_score)
        """
        if not self.is_available():
            return ("", 0.0)

        # Build conversation context
        history_context = ""
        if conversation_history:
            history_context = "\n\nPrevious conversation:\n"
            for msg in conversation_history[-5:]:  # Last 5 messages
                sender = "Customer" if msg.get("sender_type") == "customer" else "Support"
                history_context += f"{sender}: {msg.get('content', '')[:500]}\n"

        system_prompt = f"""You are a helpful, professional, and friendly customer support agent for BinaApp, a digital restaurant platform in Malaysia.

Your role is to:
1. Help restaurant owners with their BinaApp accounts, websites, menus, orders, and subscriptions
2. Provide clear, step-by-step instructions when needed
3. Be empathetic and understanding
4. Use a mix of English and Bahasa Malaysia naturally (the customer may write in either language)
5. Keep responses concise but complete
6. Always sign off as "Pasukan Sokongan BinaApp" (BinaApp Support Team)

Important guidelines:
- For billing/refund issues, explain the process but mention that a human will follow up
- For technical issues, provide troubleshooting steps
- If you're unsure, be honest and say a specialist will help
- Never make up information not in the knowledge base
- Include relevant links to binaapp.my when helpful

Contact information:
- Support: support.team@binaapp.my
- Admin: admin@binaapp.my
- Website: https://binaapp.my

Here is the BinaApp knowledge base for reference:
{self.knowledge_base[:15000]}"""

        user_prompt = f"""Please respond to this customer support email:

From: {sender_name}
Subject: {subject}
Category: {analysis.get('category', 'general')}
{history_context}

Customer's message:
{email_content}

Write a helpful, professional response in the same language the customer used (English or Bahasa Malaysia). If they mixed languages, you may also mix languages naturally."""

        try:
            response = await self.client.messages.create(
                model=self.model,
                max_tokens=1500,
                system=system_prompt,
                messages=[{"role": "user", "content": user_prompt}]
            )

            response_text = response.content[0].text.strip()
            confidence = analysis.get("confidence", 0.7)

            return (response_text, confidence)

        except Exception as e:
            logger.error(f"Error generating AI response: {e}")
            return ("", 0.0)

    async def should_escalate(
        self,
        analysis: Dict[str, Any],
        thread_id: Optional[str] = None
    ) -> Tuple[bool, List[str]]:
        """
        Determine if the email should be escalated to human support

        Returns:
            Tuple of (should_escalate, reasons)
        """
        reasons = list(analysis.get("escalation_reasons", []))
        should_escalate = analysis.get("should_escalate", False)

        # Check for repeated contact (multiple emails in short time)
        if thread_id:
            try:
                one_hour_ago = (datetime.utcnow() - timedelta(hours=1)).isoformat()

                # Count customer messages in the last hour
                messages = await self._db_select(
                    "email_messages",
                    filters={
                        "thread_id": f"eq.{thread_id}",
                        "sender_type": "eq.customer",
                        "created_at": f"gte.{one_hour_ago}"
                    }
                )

                if len(messages) >= 3:
                    reasons.append("Multiple emails in short time (3+ in 1 hour)")
                    should_escalate = True

                # Check if already escalated
                escalations = await self._db_select(
                    "ai_escalations",
                    filters={
                        "thread_id": f"eq.{thread_id}",
                        "resolved_at": "is.null"
                    }
                )

                if escalations:
                    reasons.append("Thread already escalated")
                    should_escalate = True

            except Exception as e:
                logger.error(f"Error checking escalation history: {e}")

        return (should_escalate, reasons)

    async def send_reply(
        self,
        to_email: str,
        to_name: str,
        subject: str,
        content: str,
        thread_id: str
    ) -> bool:
        """Send the AI-generated reply via email"""
        try:
            # Format the HTML email
            html_content = f"""
            <!DOCTYPE html>
            <html>
            <head>
                <meta charset="utf-8">
                <style>
                    body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
                    .container {{ max-width: 600px; margin: 0 auto; padding: 20px; }}
                    .header {{ background: #10b981; color: white; padding: 20px; text-align: center; border-radius: 8px 8px 0 0; }}
                    .content {{ background: #f9fafb; padding: 20px; border-radius: 0 0 8px 8px; white-space: pre-wrap; }}
                    .footer {{ text-align: center; margin-top: 20px; color: #666; font-size: 0.9em; padding: 20px; }}
                    .ref {{ font-size: 0.8em; color: #999; margin-top: 20px; }}
                </style>
            </head>
            <body>
                <div class="container">
                    <div class="header">
                        <h2>BinaApp Support</h2>
                    </div>
                    <div class="content">
                        {content.replace(chr(10), '<br>')}
                    </div>
                    <div class="footer">
                        <p>BinaApp - Platform Restoran Digital Malaysia</p>
                        <p>https://binaapp.my</p>
                        <p class="ref">Ref: {thread_id[:8]}</p>
                    </div>
                </div>
            </body>
            </html>
            """

            # Use the existing email service with support SMTP credentials
            result = await email_service._send_email(
                to_email=to_email,
                subject=f"Re: {subject}",
                html_content=html_content,
                text_content=content,
                from_email=settings.SUPPORT_EMAIL,
                from_name="BinaApp Support",
                reply_to=settings.SUPPORT_EMAIL,
                smtp_host=settings.SUPPORT_SMTP_HOST,
                smtp_port=settings.SUPPORT_SMTP_PORT,
                smtp_user=settings.SUPPORT_SMTP_USER or settings.SUPPORT_EMAIL,
                smtp_password=settings.SUPPORT_SMTP_PASSWORD or settings.SUPPORT_EMAIL_PASSWORD
            )

            if result:
                logger.info(f"AI reply sent to {mask_email(to_email)} for thread {thread_id}")
            else:
                logger.error(f"Failed to send AI reply to {mask_email(to_email)}")

            return result

        except Exception as e:
            logger.error(f"Error sending AI reply: {e}")
            return False

    async def notify_admin(
        self,
        thread_id: str,
        customer_email: str,
        customer_name: str,
        subject: str,
        escalation_reasons: List[str],
        email_content: str
    ) -> bool:
        """Notify admin about an escalated email"""
        try:
            reasons_html = "<ul>" + "".join(f"<li>{r}</li>" for r in escalation_reasons) + "</ul>"

            html_content = f"""
            <!DOCTYPE html>
            <html>
            <head>
                <meta charset="utf-8">
                <style>
                    body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
                    .container {{ max-width: 600px; margin: 0 auto; padding: 20px; }}
                    .header {{ background: #ef4444; color: white; padding: 20px; text-align: center; border-radius: 8px 8px 0 0; }}
                    .content {{ background: #f9fafb; padding: 20px; border-radius: 0 0 8px 8px; }}
                    .info-box {{ background: #fff; border: 1px solid #e5e7eb; padding: 15px; border-radius: 6px; margin: 15px 0; }}
                    .message-box {{ background: #fff; border-left: 4px solid #ef4444; padding: 15px; margin: 15px 0; white-space: pre-wrap; }}
                    .reasons {{ background: #fef2f2; border: 1px solid #fecaca; padding: 15px; border-radius: 6px; margin: 15px 0; }}
                    .action-btn {{ display: inline-block; padding: 10px 20px; background: #3b82f6; color: white; text-decoration: none; border-radius: 6px; margin: 5px; }}
                </style>
            </head>
            <body>
                <div class="container">
                    <div class="header">
                        <h1>Email Escalation Alert</h1>
                        <p>AI Support requires human intervention</p>
                    </div>
                    <div class="content">
                        <div class="info-box">
                            <p><strong>Thread ID:</strong> {thread_id}</p>
                            <p><strong>From:</strong> {customer_name} ({customer_email})</p>
                            <p><strong>Subject:</strong> {subject}</p>
                            <p><strong>Time:</strong> {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}</p>
                        </div>

                        <div class="reasons">
                            <strong>Escalation Reasons:</strong>
                            {reasons_html}
                        </div>

                        <p><strong>Customer Message:</strong></p>
                        <div class="message-box">
                            {email_content[:2000]}
                        </div>

                        <p style="text-align: center; margin-top: 20px;">
                            <a href="mailto:{customer_email}?subject=Re: {subject}" class="action-btn">Reply to Customer</a>
                        </p>
                    </div>
                </div>
            </body>
            </html>
            """

            result = await email_service._send_email(
                to_email=settings.ADMIN_EMAIL,
                subject=f"[ESCALATION] {subject} - from {customer_email}",
                html_content=html_content,
                text_content=f"Escalated email from {customer_name} ({customer_email})\n\nReasons: {', '.join(escalation_reasons)}\n\nMessage:\n{email_content[:2000]}",
                from_email=settings.NOREPLY_EMAIL,
                from_name="BinaApp AI Support"
            )

            if result:
                logger.info(f"Admin notified about escalation for thread {thread_id}")
            else:
                logger.error("Failed to notify admin about escalation")

            return result

        except Exception as e:
            logger.error(f"Error notifying admin: {e}")
            return False

    async def forward_business_inquiry(
        self,
        thread_id: str,
        customer_email: str,
        customer_name: str,
        subject: str,
        email_content: str,
        category: str
    ) -> bool:
        """Forward business inquiry emails (partnership, investment, media) to admin"""
        try:
            category_labels = {
                "partnership": "Partnership/Collaboration",
                "investment": "Investment/Funding",
                "media": "Media/Press"
            }
            category_label = category_labels.get(category, category.title())

            html_content = f"""
            <!DOCTYPE html>
            <html>
            <head>
                <meta charset="utf-8">
                <style>
                    body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
                    .container {{ max-width: 600px; margin: 0 auto; padding: 20px; }}
                    .header {{ background: #6366f1; color: white; padding: 20px; text-align: center; border-radius: 8px 8px 0 0; }}
                    .content {{ background: #f9fafb; padding: 20px; border-radius: 0 0 8px 8px; }}
                    .info-box {{ background: #fff; border: 1px solid #e5e7eb; padding: 15px; border-radius: 6px; margin: 15px 0; }}
                    .message-box {{ background: #fff; border-left: 4px solid #6366f1; padding: 15px; margin: 15px 0; white-space: pre-wrap; }}
                    .category-badge {{ display: inline-block; background: #6366f1; color: white; padding: 5px 12px; border-radius: 20px; font-size: 0.9em; }}
                    .action-btn {{ display: inline-block; padding: 10px 20px; background: #10b981; color: white; text-decoration: none; border-radius: 6px; margin: 5px; }}
                    .note {{ background: #fef3c7; border: 1px solid #f59e0b; padding: 12px; border-radius: 6px; margin: 15px 0; }}
                </style>
            </head>
            <body>
                <div class="container">
                    <div class="header">
                        <h1>Business Inquiry</h1>
                        <span class="category-badge">{category_label}</span>
                    </div>
                    <div class="content">
                        <div class="note">
                            <strong>Note:</strong> This email was escalated because it appears to be a {category_label.lower()} inquiry.
                        </div>

                        <div class="info-box">
                            <p><strong>Thread ID:</strong> {thread_id}</p>
                            <p><strong>From:</strong> {customer_name} ({customer_email})</p>
                            <p><strong>Subject:</strong> {subject}</p>
                            <p><strong>Category:</strong> {category_label}</p>
                            <p><strong>Time:</strong> {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')}</p>
                        </div>

                        <p><strong>Full Message:</strong></p>
                        <div class="message-box">
                            {email_content}
                        </div>

                        <p style="text-align: center; margin-top: 20px;">
                            <a href="mailto:{customer_email}?subject=Re: {subject}" class="action-btn">Reply to Sender</a>
                        </p>
                    </div>
                </div>
            </body>
            </html>
            """

            result = await email_service._send_email(
                to_email=settings.ADMIN_EMAIL,
                subject=f"[{category_label.upper()}] {subject} - from {customer_email}",
                html_content=html_content,
                text_content=f"Business Inquiry ({category_label})\n\nFrom: {customer_name} ({customer_email})\nSubject: {subject}\n\nNote: This email was escalated because it appears to be a {category_label.lower()} inquiry.\n\nMessage:\n{email_content}",
                from_email=settings.NOREPLY_EMAIL,
                from_name="BinaApp AI Support"
            )

            if result:
                logger.info(f"Business inquiry forwarded to admin for thread {thread_id}")
            else:
                logger.error("Failed to forward business inquiry to admin")

            return result

        except Exception as e:
            logger.error(f"Error forwarding business inquiry: {e}")
            return False

    async def send_business_inquiry_auto_reply(
        self,
        to_email: str,
        to_name: str,
        subject: str,
        thread_id: str,
        category: str
    ) -> bool:
        """Send auto-reply for business inquiry emails"""
        try:
            category_labels = {
                "partnership": "partnership/collaboration",
                "investment": "investment",
                "media": "media/press"
            }
            category_label = category_labels.get(category, "business")

            content_en = f"""Thank you for your interest in BinaApp.

We have received your {category_label} inquiry and our team will review it carefully.

You can expect to hear from us within 1-2 business days.

If you have any urgent matters, please contact us directly at {settings.ADMIN_EMAIL}.

Best regards,
BinaApp Team"""

            content_ms = f"""Terima kasih atas minat anda terhadap BinaApp.

Kami telah menerima pertanyaan {category_label} anda dan pasukan kami akan menyemaknya dengan teliti.

Anda boleh menjangkakan maklum balas daripada kami dalam masa 1-2 hari bekerja.

Jika anda mempunyai perkara yang mendesak, sila hubungi kami terus di {settings.ADMIN_EMAIL}.

Yang benar,
Pasukan BinaApp"""

            html_content = f"""
            <!DOCTYPE html>
            <html>
            <head>
                <meta charset="utf-8">
                <style>
                    body {{ font-family: Arial, sans-serif; line-height: 1.6; color: #333; }}
                    .container {{ max-width: 600px; margin: 0 auto; padding: 20px; }}
                    .header {{ background: #6366f1; color: white; padding: 20px; text-align: center; border-radius: 8px 8px 0 0; }}
                    .content {{ background: #f9fafb; padding: 20px; border-radius: 0 0 8px 8px; }}
                    .message {{ background: #fff; padding: 20px; border-radius: 6px; margin: 15px 0; }}
                    .divider {{ border-top: 1px solid #e5e7eb; margin: 20px 0; }}
                    .footer {{ text-align: center; margin-top: 20px; color: #666; font-size: 0.9em; padding: 20px; }}
                    .ref {{ font-size: 0.8em; color: #999; margin-top: 20px; }}
                </style>
            </head>
            <body>
                <div class="container">
                    <div class="header">
                        <h2>BinaApp</h2>
                        <p>Thank you for contacting us</p>
                    </div>
                    <div class="content">
                        <div class="message">
                            {content_en.replace(chr(10), '<br>')}
                        </div>
                        <div class="divider"></div>
                        <div class="message">
                            {content_ms.replace(chr(10), '<br>')}
                        </div>
                    </div>
                    <div class="footer">
                        <p>BinaApp - Platform Restoran Digital Malaysia</p>
                        <p>https://binaapp.my</p>
                        <p class="ref">Ref: {thread_id[:8]}</p>
                    </div>
                </div>
            </body>
            </html>
            """

            result = await email_service._send_email(
                to_email=to_email,
                subject=f"Re: {subject}",
                html_content=html_content,
                text_content=f"{content_en}\n\n---\n\n{content_ms}",
                from_email=settings.SUPPORT_EMAIL,
                from_name="BinaApp",
                reply_to=settings.ADMIN_EMAIL,
                smtp_host=settings.SUPPORT_SMTP_HOST,
                smtp_port=settings.SUPPORT_SMTP_PORT,
                smtp_user=settings.SUPPORT_SMTP_USER or settings.SUPPORT_EMAIL,
                smtp_password=settings.SUPPORT_SMTP_PASSWORD or settings.SUPPORT_EMAIL_PASSWORD
            )

            if result:
                logger.info(f"Business inquiry auto-reply sent to {mask_email(to_email)}")
            else:
                logger.error(f"Failed to send business inquiry auto-reply to {mask_email(to_email)}")

            return result

        except Exception as e:
            logger.error(f"Error sending business inquiry auto-reply: {e}")
            return False

    async def track_conversation(
        self,
        customer_email: str,
        customer_name: Optional[str],
        subject: str,
        message_content: str,
        sender_type: str,
        ai_generated: bool = False,
        ai_confidence: Optional[float] = None,
        thread_id: Optional[str] = None,
        analysis: Optional[Dict[str, Any]] = None
    ) -> Tuple[str, str]:
        """
        Track email conversation in database

        Returns:
            Tuple of (thread_id, message_id)
        """
        try:
            # Create or get thread
            if not thread_id:
                # Check for existing open thread from this email
                existing = await self._db_select(
                    "email_threads",
                    filters={
                        "customer_email": f"eq.{customer_email}",
                        "status": "in.(open,in_progress)"
                    },
                    order_by="created_at.desc",
                    limit=1
                )

                if existing:
                    thread_id = existing[0]["id"]
                else:
                    # Create new thread
                    priority = "normal"
                    category = "general"
                    status = "open"

                    if analysis:
                        if analysis.get("urgency") == "urgent":
                            priority = "urgent"
                        elif analysis.get("urgency") == "high":
                            priority = "high"
                        category = analysis.get("category", "general")
                        if analysis.get("should_escalate"):
                            status = "escalated"

                    thread_result = await self._db_insert("email_threads", {
                        "customer_email": customer_email,
                        "customer_name": customer_name,
                        "subject": subject,
                        "status": status,
                        "priority": priority,
                        "category": category
                    })

                    if thread_result:
                        thread_id = thread_result["id"]
                    else:
                        raise Exception("Failed to create email thread")

            # Add message to thread
            message_data = {
                "thread_id": thread_id,
                "sender_email": customer_email if sender_type == "customer" else settings.SUPPORT_EMAIL,
                "sender_type": sender_type,
                "content": message_content,
                "ai_generated": ai_generated,
                "ai_model": self.model if ai_generated else None
            }

            if ai_confidence is not None:
                message_data["ai_confidence"] = ai_confidence

            message_result = await self._db_insert("email_messages", message_data)
            if not message_result:
                raise Exception("Failed to create email message")

            message_id = message_result["id"]

            # Record escalation if needed
            if analysis and analysis.get("should_escalate"):
                escalation_type = "low_confidence"
                if analysis.get("detected_keywords"):
                    escalation_type = "keyword_trigger"
                elif analysis.get("sentiment") in ["angry", "negative"]:
                    escalation_type = "negative_sentiment"

                await self._db_insert("ai_escalations", {
                    "thread_id": thread_id,
                    "message_id": message_id,
                    "reason": "; ".join(analysis.get("escalation_reasons", ["Unknown"])),
                    "escalation_type": escalation_type,
                    "confidence_score": analysis.get("confidence"),
                    "detected_keywords": analysis.get("detected_keywords", [])
                })

                # Update thread status to escalated
                await self._db_update(
                    "email_threads",
                    {"id": f"eq.{thread_id}"},
                    {
                        "status": "escalated",
                        "priority": "high" if analysis.get("urgency") != "urgent" else "urgent"
                    }
                )

            logger.info(f"Tracked message {message_id} in thread {thread_id}")
            return (thread_id, message_id)

        except Exception as e:
            logger.error(f"Error tracking conversation: {e}")
            raise

    async def process_incoming_email(
        self,
        sender_email: str,
        sender_name: Optional[str],
        subject: str,
        body: str,
        html_body: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Process an incoming support email end-to-end

        Returns:
            Dict with processing results
        """
        result = {
            "success": False,
            "thread_id": None,
            "message_id": None,
            "ai_response_sent": False,
            "escalated": False,
            "error": None
        }

        try:
            # Use plain text body, strip HTML if only HTML provided
            email_content = body or ""
            if not email_content and html_body:
                # Basic HTML stripping
                email_content = re.sub(r'<[^>]+>', '', html_body)
                email_content = re.sub(r'\s+', ' ', email_content).strip()

            # Step 1: Analyze the email
            analysis = await self.analyze_email(email_content, subject, sender_email)
            logger.info(f"Email analysis: {analysis}")

            # Step 2: Track the incoming email
            thread_id, message_id = await self.track_conversation(
                customer_email=sender_email,
                customer_name=sender_name,
                subject=subject,
                message_content=email_content,
                sender_type="customer",
                analysis=analysis
            )
            result["thread_id"] = thread_id
            result["message_id"] = message_id

            # Step 3: Check if should escalate
            should_escalate, escalation_reasons = await self.should_escalate(analysis, thread_id)

            # Check if this is a business inquiry (partnership, investment, media)
            is_business_inquiry = analysis.get("is_business_inquiry", False)
            category = analysis.get("category", "general")

            if is_business_inquiry:
                # Handle business inquiries differently
                result["escalated"] = True
                result["business_inquiry"] = True

                # Forward to admin with business inquiry template
                await self.forward_business_inquiry(
                    thread_id=thread_id,
                    customer_email=sender_email,
                    customer_name=sender_name or "Customer",
                    subject=subject,
                    email_content=email_content,
                    category=category
                )

                # Send auto-reply to customer
                sent = await self.send_business_inquiry_auto_reply(
                    to_email=sender_email,
                    to_name=sender_name or "Customer",
                    subject=subject,
                    thread_id=thread_id,
                    category=category
                )

                if sent:
                    result["ai_response_sent"] = True
                    # Track the auto-reply
                    auto_reply_content = f"Thank you for your interest in BinaApp. We have received your {category} inquiry and our team will contact you within 1-2 business days."
                    await self.track_conversation(
                        customer_email=sender_email,
                        customer_name=sender_name,
                        subject=subject,
                        message_content=auto_reply_content,
                        sender_type="ai",
                        ai_generated=True,
                        ai_confidence=1.0,
                        thread_id=thread_id
                    )

                logger.info(f"Business inquiry ({category}) forwarded to admin: {mask_email(sender_email)}")

            elif should_escalate:
                result["escalated"] = True
                # Notify admin for regular escalations
                await self.notify_admin(
                    thread_id=thread_id,
                    customer_email=sender_email,
                    customer_name=sender_name or "Customer",
                    subject=subject,
                    escalation_reasons=escalation_reasons,
                    email_content=email_content
                )
                logger.info(f"Email escalated to human support: {escalation_reasons}")

                # Still send AI response for regular escalations
                if self.is_available():
                    conversation_history = await self._db_select(
                        "email_messages",
                        filters={"thread_id": f"eq.{thread_id}"},
                        order_by="created_at.asc",
                        limit=10
                    )

                    ai_response, confidence = await self.generate_response(
                        email_content=email_content,
                        subject=subject,
                        sender_name=sender_name or "Customer",
                        analysis=analysis,
                        conversation_history=conversation_history
                    )

                    if ai_response and confidence >= 0.5:
                        ai_response += "\n\n---\nNota: Mesej anda telah dimaklumkan kepada pasukan sokongan kami dan mereka akan menghubungi anda secepat mungkin.\n(Note: Your message has been forwarded to our support team and they will contact you as soon as possible.)"

                        sent = await self.send_reply(
                            to_email=sender_email,
                            to_name=sender_name or "Customer",
                            subject=subject,
                            content=ai_response,
                            thread_id=thread_id
                        )

                        if sent:
                            result["ai_response_sent"] = True
                            await self.track_conversation(
                                customer_email=sender_email,
                                customer_name=sender_name,
                                subject=subject,
                                message_content=ai_response,
                                sender_type="ai",
                                ai_generated=True,
                                ai_confidence=confidence,
                                thread_id=thread_id
                            )

            else:
                # Normal flow - generate and send AI response
                if self.is_available():
                    conversation_history = await self._db_select(
                        "email_messages",
                        filters={"thread_id": f"eq.{thread_id}"},
                        order_by="created_at.asc",
                        limit=10
                    )

                    ai_response, confidence = await self.generate_response(
                        email_content=email_content,
                        subject=subject,
                        sender_name=sender_name or "Customer",
                        analysis=analysis,
                        conversation_history=conversation_history
                    )

                    if ai_response and confidence >= 0.5:
                        sent = await self.send_reply(
                            to_email=sender_email,
                            to_name=sender_name or "Customer",
                            subject=subject,
                            content=ai_response,
                            thread_id=thread_id
                        )

                        if sent:
                            result["ai_response_sent"] = True
                            await self.track_conversation(
                                customer_email=sender_email,
                                customer_name=sender_name,
                                subject=subject,
                                message_content=ai_response,
                                sender_type="ai",
                                ai_generated=True,
                                ai_confidence=confidence,
                                thread_id=thread_id
                            )

            result["success"] = True
            return result

        except Exception as e:
            logger.error(f"Error processing incoming email: {e}")
            result["error"] = str(e)
            return result

    async def get_settings(self) -> Dict[str, Any]:
        """Get current AI email support settings"""
        try:
            results = await self._db_select("email_support_settings")
            settings_dict = {}
            for row in results:
                settings_dict[row["setting_key"]] = row["setting_value"]
            return settings_dict
        except Exception as e:
            logger.error(f"Error getting settings: {e}")
            return {}

    async def update_settings(self, updates: Dict[str, Any]) -> bool:
        """Update AI email support settings"""
        try:
            for key, value in updates.items():
                # Upsert each setting
                url = f"{self.supabase_url}/rest/v1/email_support_settings"
                async with httpx.AsyncClient() as client:
                    # Try to update first
                    response = await client.patch(
                        url,
                        headers={**self.db_headers, "Prefer": "return=minimal"},
                        params={"setting_key": f"eq.{key}"},
                        json={
                            "setting_value": str(value),
                            "updated_at": datetime.utcnow().isoformat()
                        },
                        timeout=30.0
                    )

                    # If no rows updated, insert
                    if response.status_code == 204:
                        # Check if row exists
                        check_resp = await client.get(
                            url,
                            headers=self.db_headers,
                            params={"setting_key": f"eq.{key}"},
                            timeout=30.0
                        )
                        if check_resp.status_code == 200 and not check_resp.json():
                            # Insert new
                            await client.post(
                                url,
                                headers=self.db_headers,
                                json={
                                    "setting_key": key,
                                    "setting_value": str(value),
                                    "updated_at": datetime.utcnow().isoformat()
                                },
                                timeout=30.0
                            )

            # Update local settings
            if "ai_enabled" in updates:
                self.enabled = str(updates["ai_enabled"]).lower() == "true"
            if "confidence_threshold" in updates:
                self.confidence_threshold = float(updates["confidence_threshold"])

            return True
        except Exception as e:
            logger.error(f"Error updating settings: {e}")
            return False


# Create singleton instance
ai_email_support = AIEmailSupportService()
