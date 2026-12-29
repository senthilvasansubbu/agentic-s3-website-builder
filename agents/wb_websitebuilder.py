"""
Website builder feature logic module.
Contains extracted orchestrator helpers from crew_main_legacy.py.
"""

import html
import re
from typing import List, Dict


def _matching_reference_image(image_tag: str, reference_images: list) -> str | None:
    from bs4 import BeautifulSoup
    from urllib.parse import unquote, urlparse

    image = BeautifulSoup(image_tag, "html.parser").find("img")
    alt = image.get("alt", "") if image else ""
    generic = {"image", "photo", "picture", "product", "products", "glasses", "eyeglasses", "eyewear", "frame", "frames"}
    words = {word for word in re.findall(r"[a-z0-9]+", alt.lower()) if len(word) >= 3 and word not in generic}
    best_url = None
    best_score = 0
    for url in reference_images:
        path_words = set(re.findall(r"[a-z0-9]+", unquote(urlparse(url).path).lower()))
        score = len(words & path_words)
        if score > best_score:
            best_url, best_score = url, score
    return best_url

# ── Canonical responsive CSS block persisted into every generated page ──────
_RESPONSIVE_CSS_BLOCK = """
/* ── wb: fluid media ── */
img,video,iframe,embed,object{max-width:100%;height:auto;display:block}
img{object-fit:cover}
/* Keep media-card-carousel images uniformly framed so card copy aligns */
[id^="media-carousel-"] article img{width:100%!important;height:clamp(170px,22vw,260px)!important;object-fit:cover!important;object-position:50% 50%!important;display:block!important}
/* Responsive inline content grids (image+text, text cards) */
div[style*="grid-template-columns"][style*="1fr"]:not([data-wb-carousel="1"]){grid-template-columns:1fr!important;gap:24px!important}
@media(min-width:768px){div[style*="grid-template-columns"][style*="1fr"]:not([data-wb-carousel="1"]){grid-template-columns:repeat(2,minmax(0,1fr))!important}}
@media(min-width:1024px){div[style*="grid-template-columns"][style*="1fr"]:not([data-wb-carousel="1"]){grid-template-columns:repeat(2,minmax(0,1fr))!important}}
/* Responsive gallery/collage grid */
[data-wb-collage-grid="1"]{grid-template-columns:1fr!important}
@media(min-width:640px){[data-wb-collage-grid="1"]{grid-template-columns:repeat(2,minmax(0,1fr))!important}}
@media(min-width:900px){[data-wb-collage-grid="1"]{grid-template-columns:repeat(3,minmax(0,1fr))!important}}
@media(min-width:1200px){[data-wb-collage-grid="1"]{grid-template-columns:repeat(6,minmax(0,1fr))!important}}
/* Convert diagnostics media carousels into responsive card grids */
section[data-wb-anchor-name="product"] [id^="media-carousel-"],section[data-wb-anchor-name="biochemistry"] [id^="media-carousel-"],section[data-wb-anchor-name="electrolyte"] [id^="media-carousel-"],section[data-wb-anchor-name="haematology"] [id^="media-carousel-"],section[data-wb-anchor-name="immunoassay"] [id^="media-carousel-"],section[data-wb-anchor-name="others"] [id^="media-carousel-"]{display:grid!important;grid-auto-flow:row!important;grid-auto-columns:unset!important;grid-template-columns:1fr!important;overflow-x:visible!important;scroll-snap-type:none!important}
section[data-wb-anchor-name="product"] [id^="media-carousel-"] article,section[data-wb-anchor-name="biochemistry"] [id^="media-carousel-"] article,section[data-wb-anchor-name="electrolyte"] [id^="media-carousel-"] article,section[data-wb-anchor-name="haematology"] [id^="media-carousel-"] article,section[data-wb-anchor-name="immunoassay"] [id^="media-carousel-"] article,section[data-wb-anchor-name="others"] [id^="media-carousel-"] article{height:100%!important;display:flex!important;flex-direction:column!important;align-items:stretch!important}
@media(min-width:768px){section[data-wb-anchor-name="product"] [id^="media-carousel-"],section[data-wb-anchor-name="biochemistry"] [id^="media-carousel-"],section[data-wb-anchor-name="electrolyte"] [id^="media-carousel-"],section[data-wb-anchor-name="haematology"] [id^="media-carousel-"],section[data-wb-anchor-name="immunoassay"] [id^="media-carousel-"],section[data-wb-anchor-name="others"] [id^="media-carousel-"]{grid-template-columns:repeat(2,minmax(0,1fr))!important}}
@media(min-width:1200px){section[data-wb-anchor-name="product"] [id^="media-carousel-"],section[data-wb-anchor-name="biochemistry"] [id^="media-carousel-"],section[data-wb-anchor-name="electrolyte"] [id^="media-carousel-"],section[data-wb-anchor-name="haematology"] [id^="media-carousel-"],section[data-wb-anchor-name="immunoassay"] [id^="media-carousel-"],section[data-wb-anchor-name="others"] [id^="media-carousel-"]{grid-template-columns:repeat(4,minmax(0,1fr))!important}}
a,p,li,td,th{overflow-wrap:anywhere;word-break:break-word}
a:not([data-wb-go]):not([data-wb-dir]),button:not([data-wb-go]):not([data-wb-dir]),[role=button]:not([data-wb-go]):not([data-wb-dir]),input[type=submit],input[type=button],select{min-height:44px;min-width:44px}
input[type=text],input[type=email],input[type=tel],input[type=search],input[type=url],input[type=password],textarea,select{min-height:44px}
[data-wb-go]{min-height:unset!important;min-width:unset!important;width:9px!important;height:9px!important;padding:0!important;border-radius:999px!important}
[data-wb-dir]{min-height:unset!important;min-width:unset!important;width:32px!important;height:32px!important}

@media(max-width:991px){
    header:has(.hamburger[aria-controls="navbar"]) .navbar-container{display:flex;align-items:center;justify-content:space-between;position:relative}
    header .hamburger[aria-controls="navbar"]{display:flex!important;flex-direction:column;align-items:center;justify-content:center;gap:5px;width:44px;height:44px;padding:8px;color:#fff}
    header .hamburger[aria-controls="navbar"] span{display:block;width:22px;height:2px;margin:0;background:currentColor}
    header:has(.hamburger[aria-controls="navbar"]) #navbar{display:none}
    header:has(.hamburger[aria-controls="navbar"]) #navbar.open{display:block!important;position:absolute!important;top:100%;left:0;right:0;width:100%;max-height:calc(100vh - 80px);overflow-y:auto;background:var(--primary,#1f2937);z-index:1000}
    header:has(.hamburger[aria-controls="navbar"]) #navbar.open ul{display:flex!important;flex-direction:column;align-items:stretch;gap:0;margin:0;padding:0;list-style:none}
    header:has(.hamburger[aria-controls="navbar"]) #navbar.open a{display:block;padding:10px 12px;color:#fff}
}

/* ── wb: tablet (<=900px) ── */
@media(max-width:900px){
  .grid-2,.grid-3,.grid-4,.about-strip,.contact-grid,[class*=two-col],[class*=three-col]{grid-template-columns:1fr!important}
  .footer-grid{grid-template-columns:1fr 1fr!important}
  .cat-grid,.testi-grid,.card-grid,.product-grid{grid-template-columns:repeat(auto-fill,minmax(220px,1fr))!important}
  .section{padding:64px 5%!important}
  .hero{padding:80px 5%!important}
  .hero h1{font-size:clamp(1.8rem,5vw,3rem)!important}
  .nav-links{display:none;flex-direction:column;align-items:stretch;position:absolute;top:100%;left:0;right:0;background:var(--bg,#fff);padding:14px 16px;gap:10px;z-index:1001;border-top:1px solid rgba(0,0,0,.08);box-shadow:0 10px 28px rgba(0,0,0,.12)}
  .nav-links li{width:100%}
  .nav-links a{width:100%;padding:10px 12px;border-radius:8px}
  .nav-links.open{display:flex!important}
  .hamburger{display:block!important}
}

/* ── wb: large phone (<=767px) ── */
@media(max-width:767px){
  .section{padding:56px 4%!important}
  .hero{padding:64px 4%!important}
  .hero h1{font-size:clamp(1.7rem,6vw,2.6rem)!important}
  .cat-grid,.testi-grid,.card-grid,.product-grid{grid-template-columns:repeat(auto-fill,minmax(180px,1fr))!important}
  table{display:block;overflow-x:auto;white-space:nowrap}
}

/* ── wb: mobile (<=640px) ── */
@media(max-width:640px){
  [data-wb-go]{width:7px!important;height:7px!important}
  [data-wb-dir]{width:26px!important;height:26px!important;font-size:.8rem!important}
  [data-wb-carousel-controls="1"]{gap:5px!important}
  [data-wb-carousel-dots="1"]{gap:4px!important}
  .section{padding:48px 16px!important}
  .hero{padding:60px 16px!important;min-height:60vh!important}
  .hero h1{font-size:clamp(1.5rem,7vw,2.2rem)!important}
  .hero p{font-size:.95rem!important}
  .hero-btns{flex-direction:column!important;align-items:center!important;gap:10px!important}
  .hero-btns .btn,.hero-btns a{width:100%!important;max-width:320px!important;text-align:center!important;box-sizing:border-box!important}
  .cat-grid,.testi-grid,.card-grid,.product-grid{grid-template-columns:1fr!important}
  .about-strip,.contact-grid{grid-template-columns:1fr!important;gap:32px!important}
  .footer-grid{grid-template-columns:1fr!important}
  .footer-bottom{flex-direction:column!important;gap:12px!important;text-align:center!important}
  .form-row{grid-template-columns:1fr!important}
  #cart-sidebar{width:100vw!important}
  .booking-form{padding:24px 16px!important}
  nav,.navbar{padding:8px 12px!important}
}

/* ── wb: small phone (<=479px) ── */
@media(max-width:479px){
  .section{padding:40px 12px!important}
  .hero{padding:48px 12px!important;min-height:50vh!important}
  .hero h1{font-size:clamp(1.3rem,8vw,1.9rem)!important}
  .card{padding:18px 14px!important}
  .btn{padding:12px 20px!important;font-size:.9rem!important}
  .product-grid{grid-template-columns:1fr!important}
  footer{padding:40px 16px 20px!important}
}
"""


def _ensure_responsive_css(html: str) -> str:
    """Inject the canonical responsive <style> block into a generated page if not already present."""
    if not html or 'wb: fluid media' in html:
        return html
    # Insert just before closing </head>; if no </head>, append before </body>
    if '</head>' in html:
        return html.replace('</head>', f'<style id="wb-responsive">{_RESPONSIVE_CSS_BLOCK}</style>\n</head>', 1)
    if '</body>' in html:
        return html.replace('</body>', f'<style id="wb-responsive">{_RESPONSIVE_CSS_BLOCK}</style>\n</body>', 1)
    return html + f'<style id="wb-responsive">{_RESPONSIVE_CSS_BLOCK}</style>'


def extract_expected_spec(user_requirements: str) -> dict:
    """Extract hard requirements (name/contact/nav/categories/flags) from assembled prompt text."""
    text = user_requirements or ""

    def _pick(pattern: str) -> str:
        m = re.search(pattern, text, re.I)
        return m.group(1).strip() if m else ""

    website_name = _pick(r"WEBSITE NAME:\s*(.+)") or _pick(r"Business Name:\s*(.+)")
    email = _pick(r"Business Email:\s*([^\s]+)")
    phone = _pick(r"Business Phone:\s*([^\n]+)")
    location = _pick(r"Business Location:\s*([^\n]+)")
    logo_url = _pick(r"Business Logo URL:\s*([^\s]+)")

    categories: List[str] = []
    cat_block = re.search(
        r"Product/Service Categories \(create a visual card for EACH\):\s*(.+?)(?:\n\n|\n===|$)",
        text,
        re.S | re.I,
    )
    if cat_block:
        for line in cat_block.group(1).splitlines():
            s = line.strip().lstrip("-*").strip()
            if not s:
                continue
            low = s.lower()
            if low in {".", "our solutions", "what's new", "what’s new"}:
                continue
            categories.append(s)
    categories = list(dict.fromkeys(categories))[:8]

    nav_links: List[str] = []
    nav_match = re.search(
        r"NAVIGATION \(use exactly these items in this order\):\s*(.+)",
        text,
        re.I,
    )
    if nav_match:
        nav_links = [n.strip() for n in nav_match.group(1).split("|") if n.strip()]

    enable_blog = "=== Blog Section ===" in text
    enable_livestream = "=== Live Stream Section ===" in text
    enable_chatbot = "=== Chatbot Widget ===" in text
    non_cart_mode = (
        "=== NON-CART CATALOG DIRECTIVE ===" in text
        or bool(re.search(r"shopping cart is disabled|do\s+not\s+include\s+add\s+to\s+cart", text, re.I))
    )
    enable_shopping_cart = (
        "=== Required E-commerce Features ===" in text
        or "shopping cart/storefront must include" in text.lower()
    )
    if non_cart_mode:
        enable_shopping_cart = False

    booking_prefix = _pick(r"Order/Booking Reference Prefix:\s*([^\n]+)") or _pick(r"Reference Prefix:\s*([^\n]+)")
    booking_prefix = booking_prefix.strip()
    booking_form_disabled = bool(re.search(r"BOOKING/ORDER FORM MODE:\s*DISABLED|Booking/Order Form:\s*DISABLED", text, re.I))
    enable_booking_form = bool(booking_prefix) and not booking_form_disabled

    def _extract_numbered_urls(section_title: str) -> List[str]:
        block = re.search(
            rf"{re.escape(section_title)}\s*:\s*(.+?)(?:\n\n|\n===|$)",
            text,
            re.I | re.S,
        )
        urls: List[str] = []
        if not block:
            return urls
        for line in block.group(1).splitlines():
            m = re.search(r"\b\d+\.\s+(https?://\S+)", line.strip(), re.I)
            if not m:
                continue
            u = (m.group(1) or "").strip().rstrip(",.;)")
            if u and u not in urls:
                urls.append(u)
        return urls

    media_videos = _extract_numbered_urls("Detected Video Assets (re-use these where relevant)")
    media_audios = _extract_numbered_urls("Detected Audio Assets (re-use these where relevant)")
    media_embeds = _extract_numbered_urls("Detected Embedded Media URLs (YouTube/Vimeo/SoundCloud)")

    return {
        "website_name": website_name,
        "email": email,
        "phone": phone,
        "location": location,
        "logo_url": logo_url,
        "categories": categories,
        "nav_links": nav_links,
        "enable_blog": enable_blog,
        "enable_livestream": enable_livestream,
        "enable_chatbot": enable_chatbot,
        "enable_shopping_cart": enable_shopping_cart,
        "booking_prefix": booking_prefix,
        "enable_booking_form": enable_booking_form,
        "media_videos": media_videos,
        "media_audios": media_audios,
        "media_embeds": media_embeds,
    }

def enforce_generated_html_spec(html_code: str, user_requirements: str, website_id: str = "") -> str:
    """Force critical fields to match explicit build spec when LLM output drifts."""
    import re
    from .wb_sections import inject_products_section
    spec = extract_expected_spec(user_requirements)
    name = spec["website_name"]
    email = spec["email"]
    phone = spec["phone"]
    location = spec["location"]
    logo_url = spec.get("logo_url") or ""
    categories = spec["categories"]
    nav_links = spec.get("nav_links") or []
    enable_blog = bool(spec.get("enable_blog"))
    enable_livestream = bool(spec.get("enable_livestream"))
    enable_shopping_cart = bool(spec.get("enable_shopping_cart"))
    enable_chatbot = bool(spec.get("enable_chatbot"))
    enable_booking_form = bool(spec.get("enable_booking_form"))

    fixed = html_code
    # --- Chatbot widget injection ---
# Chatbot widget injection
    if enable_chatbot and 'id="chatbot-widget"' not in fixed:
        chatbot_widget = '''
        <!-- Chatbot Widget -->
<style>
#chatbot-widget { position: fixed; bottom: 28px; right: 28px; z-index: 400; }
#chat-toggle {
    width: 56px; height: 56px; border-radius: 50%;
    background: linear-gradient(135deg, var(--primary), var(--accent));
    border: none; color: #fff; font-size: 1.5rem; cursor: pointer;
    box-shadow: 0 4px 20px rgba(99,102,241,.5);
}
#chat-box {
    position: absolute; bottom: 70px; right: 0; width: 340px;
    background: var(--card, #fff); border: 1px solid var(--border, #e5e7eb); border-radius: 16px;
    box-shadow: 0 8px 40px rgba(0,0,0,.35);
    display: none; flex-direction: column; overflow: hidden;
}
#chat-box.open { display: flex; }
.chat-head {
    background: linear-gradient(135deg, var(--primary), var(--accent));
    color: #fff; padding: 16px 20px; font-weight: 700;
}
.chat-messages { flex: 1; height: 300px; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 10px; }
.chat-msg { max-width: 80%; padding: 10px 14px; border-radius: 12px; font-size: .88rem; line-height: 1.5; }
.chat-msg.bot  { background: #f0f2f5; align-self: flex-start; border-bottom-left-radius: 4px; }
.chat-msg.user { background: #e0e7ff; align-self: flex-end; border-bottom-right-radius: 4px; }
.chat-footer { display: flex; gap: 8px; padding: 12px; border-top: 1px solid var(--border, #e5e7eb); }
#chatInput { flex: 1; padding: 10px; border-radius: 8px; border: 1px solid var(--border, #e5e7eb); font-size: .95rem; }
#chatInput:focus { outline: none; border-color: var(--accent); }
</style>
<div id="chatbot-widget">
    <div id="chat-box">
        <div class="chat-head">🤖 AI Assistant</div>
        <div class="chat-messages" id="chatMessages">
            <div class="chat-msg bot">Hi! 👋 I'm your AI assistant. Ask me anything about this website or our services.</div>
        </div>
        <div class="chat-footer">
            <input type="text" id="chatInput" placeholder="Ask anything…" onkeydown="if(event.key==='Enter')sendChat()" />
            <button onclick="sendChat()">➤</button>
        </div>
    </div>
    <button id="chat-toggle" onclick="toggleChat()">🤖</button>
</div>
<script>
function toggleChat() {
    document.getElementById('chat-box').classList.toggle('open');
}
async function sendChat() {
    const input = document.getElementById('chatInput');
    const msg = input.value.trim();
    if (!msg) return;
    input.value = '';
    appendChatMsg(msg, 'user');
    appendChatMsg('…', 'bot', 'chat-typing');
    const res = await fetch('/chatbot/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: msg, context: 'visitor' })
    }).then(r => r.json()).catch(() => ({}));
    document.getElementById('chat-typing')?.remove();
    appendChatMsg(res.reply || 'Sorry, I could not process that.', 'bot');
}
function appendChatMsg(text, role, id = '') {
    const el = document.createElement('div');
    el.className = 'chat-msg ' + role;
    if (id) el.id = id;
    el.textContent = text;
    const box = document.getElementById('chatMessages');
    box.appendChild(el);
    box.scrollTop = box.scrollHeight;
}
</script>
'''


        if '</body>' in fixed:
            fixed = fixed.replace('</body>', chatbot_widget + '\n</body>', 1)
        else:
            fixed += chatbot_widget


    media_videos = list(spec.get("media_videos") or [])
    media_audios = list(spec.get("media_audios") or [])
    media_embeds = list(spec.get("media_embeds") or [])

    # --- Media section injection/enrichment ---
    # Deduplicate at orchestrator level: only inject missing types
    video_exists = bool(re.search(r'<video[\s>]', fixed))
    audio_exists = bool(re.search(r'<audio[\s>]', fixed))
    # For embeds, check for known platforms in iframes
    embed_exists = bool(re.search(r'<iframe[^>]+src=["\']?[^"\'>]*(youtube|youtu\\.be|vimeo|soundcloud)[^"\'>]*["\']?', fixed, re.I))

    inject_videos = [] if video_exists else media_videos  # Inject all if missing
    inject_audios = [] if audio_exists else media_audios  # Inject all if missing
    inject_embeds = [] if embed_exists else media_embeds  # Inject all if missing

    from agents.wb_media import inject_or_enrich_media_section
    fixed = inject_or_enrich_media_section(fixed, inject_videos, inject_audios, inject_embeds)

    is_medical_domain = bool(re.search(
        r"\b(doctor|clinic|patient|medical|medicinal|diagnostic|diagnostics|pharma|pharmaceutical|laboratory|lab\s*equipment|reagent|reseller|distributor)\b",
        user_requirements or "",
        re.I,
    ))

    def _slug(label: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", (label or "").lower()).strip("-") or "section"

    def _nav_anchor(label: str, id_set: set[str]) -> str:
        low = (label or "").strip().lower()
        norm = re.sub(r"[^a-z0-9]+", "", low)
        if "home" in low:
            return "#home"
        if "about" in low:
            return "#about-us" if "about-us" in id_set else "#about"
        if "service" in low:
            return "#services" if "services" in id_set else "#products"
        if "contact" in low:
            return "#contact"
        if "book" in low or "appoint" in low:
            if "booknow" in id_set:
                return "#booknow"
            if "booking" in id_set:
                return "#booking"
            return "#contact"
        if "testimonial" in low or "review" in low:
            return "#testimonials"
        if "blog" in low:
            return "/blog"
        if "shop" in low:
            return "/shop"
        if "live" in low:
            return "#livestream"
        candidate = _slug(label)
        return f"#{candidate}" if candidate in id_set else f"#{candidate}"

    def _replace_section_copy(
        markup: str,
        section_id: str,
        heading: str | None = None,
        subheading: str | None = None,
        description: str | None = None,
    ) -> str:
        pattern = re.compile(
            rf'(<section[^>]*id=["\']{re.escape(section_id)}["\'][^>]*>)(.*?)(</section>)',
            re.I | re.S,
        )
        match = pattern.search(markup)
        if not match:
            return markup
        inner = match.group(2)
        if heading and re.search(r'<h2[^>]*>', inner, re.I):
            inner = re.sub(r'(<h2[^>]*>)(.*?)(</h2>)', rf'\1{heading}\3', inner, count=1, flags=re.I | re.S)
        if subheading and re.search(r'<h3[^>]*class=["\'][^"\']*subheading[^"\']*["\'][^>]*>', inner, re.I):
            inner = re.sub(r'(<h3[^>]*class=["\'][^"\']*subheading[^"\']*["\'][^>]*>)(.*?)(</h3>)', rf'\1{subheading}\3', inner, count=1, flags=re.I | re.S)
        if description and re.search(r'<p[^>]*class=["\'][^"\']*section-desc[^"\']*["\'][^>]*>', inner, re.I):
            inner = re.sub(r'(<p[^>]*class=["\'][^"\']*section-desc[^"\']*["\'][^>]*>)(.*?)(</p>)', rf'\1{description}\3', inner, count=1, flags=re.I | re.S)
        return markup[:match.start(2)] + inner + markup[match.end(2):]

    # --- Brand and content normalization ---
    if name:
        brand_containers = re.findall(
            r'(<(?:a|span|div|p|h[1-6])[^>]*\b(?:class|id)=["\'](?:[^"\']*\s)?(?:logo|nav-logo|navbar-logo|brand|navbar-brand|footer-brand|site-name|company-name)(?:\s[^"\']*)?["\'][^>]*>)(.*?)(</(?:a|span|div|p|h[1-6])>)',
            fixed, re.I | re.S,
        )
        brand_candidates: List[str] = []
        for open_tag, content, close_tag in brand_containers:
            stripped = re.sub(r"<[^>]+>", "", content).strip()
            if stripped and stripped.lower() != name.lower():
                brand_candidates.append(stripped)
                fixed = fixed.replace(open_tag + content + close_tag, open_tag + content.replace(stripped, name) + close_tag, 1)

        wrong_names: List[str] = []
        for pat in [
            r"<title>(.*?)</title>",
            r"<h1[^>]*>(.*?)</h1>",
            r'class=["\'][^"\']*logo[^"\']*["\'][^>]*>(.*?)</',
            r'class=["\'](?:[^"\']*\s)?(?:brand|navbar-brand|footer-brand)(?:\s[^"\']*)?["\'][^>]*>(.*?)</',
        ]:
            match = re.search(pat, fixed, re.I | re.S)
            if not match:
                continue
            candidate = re.sub(r"<[^>]+>", "", match.group(1)).strip()
            if candidate and candidate.lower() != name.lower() and len(candidate) > 2:
                wrong_names.append(candidate)
        for wrong in wrong_names:
            fixed = re.sub(re.escape(wrong), name, fixed, flags=re.I)
        for wrong in brand_candidates:
            fixed = re.sub(re.escape(wrong), name, fixed, flags=re.I)

        for pat in [
            r"Your Business Name",
            r"Your Company Name",
            r"Company Name",
            r"Site Name",
            r"Business Name",
            r"Organization Name",
        ]:
            fixed = re.sub(pat, name, fixed, flags=re.I)

        if re.search(r"<title>.*?</title>", fixed, re.I | re.S):
            fixed = re.sub(r"<title>.*?</title>", f"<title>{name}</title>", fixed, count=1, flags=re.I | re.S)
        if re.search(r"<h1[^>]*>.*?</h1>", fixed, re.I | re.S):
            fixed = re.sub(r"<h1[^>]*>.*?</h1>", f"<h1>{name}</h1>", fixed, count=1, flags=re.I | re.S)

    if email:
        fixed = re.sub(r"mailto:[^\"'\s]+", f"mailto:{email}", fixed, flags=re.I)
        fixed = re.sub(r">[^<]*[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}[^<]*<", f">{email}<", fixed)

    if phone:
        tel_value = re.sub(r"[^+\d]", "", phone)
        if tel_value:
            fixed = re.sub(r"tel:[^\"'\s]+", f"tel:{tel_value}", fixed, flags=re.I)
            fixed = re.sub(
                r'(<a[^>]*href=["\']tel:[^"\']+["\'][^>]*>)(.*?)(</a>)',
                lambda m: f"{m.group(1)}{phone}{m.group(3)}",
                fixed,
                flags=re.I | re.S,
            )
        fixed = re.sub(r'(?<![\w@])(?:\+?\d[\d\s().-]{7,}\d)', phone, fixed, count=1)

    if nav_links:
        id_set = {m.group(1).lower() for m in re.finditer(r'id=["\']([^"\']+)["\']', fixed, re.I)}
        nav_items_html = "".join(
            f'<a href="{_nav_anchor(item, id_set)}" role="menuitem" tabindex="0">{item}</a>'
            for item in nav_links
        )
        mobile_nav_html = "".join(f'<a href="{_nav_anchor(item, id_set)}">{item}</a>' for item in nav_links)
        fixed = re.sub(
            r'(<div[^>]*class=["\'][^"\']*navbar-nav[^"\']*["\'][^>]*role=["\']menubar["\'][^>]*>)(.*?)(</div>)',
            rf'\1{nav_items_html}\3',
            fixed,
            count=1,
            flags=re.I | re.S,
        )
        fixed = re.sub(
            r'(<div[^>]*class=["\'][^"\']*navbar-mobile-menu[^"\']*["\'][^>]*>)(.*?)(</div>)',
            rf'\1{mobile_nav_html}\3',
            fixed,
            count=1,
            flags=re.I | re.S,
        )
        cta_label = nav_links[-1]
        cta_href = _nav_anchor(cta_label, id_set)
        fixed = re.sub(
            r'(<div[^>]*class=["\'][^"\']*navbar-cta[^"\']*["\'][^>]*>)(.*?)(</div>)',
            rf'\1<a href="{cta_href}"><button type="button">{cta_label}</button></a>\3',
            fixed,
            count=1,
            flags=re.I | re.S,
        )

    if location:
        location_clean = re.sub(r"\s+", " ", location).strip(" ,;")
        from urllib.parse import quote_plus
        map_query = quote_plus(location_clean)
        fixed = re.sub(
            r'(<iframe[^>]*src=["\'])https?://(?:www\.)?google\.com/maps[^"\']*(["\'][^>]*>)',
            lambda match: f'{match.group(1)}https://www.google.com/maps?q={map_query}&output=embed{match.group(2)}',
            fixed,
            flags=re.I,
        )
        fixed = re.sub(
            r'(<address\b[^>]*>).*?(</address>)',
            lambda match: f'{match.group(1)}{html.escape(location_clean)}{match.group(2)}',
            fixed,
            count=1,
            flags=re.I | re.S,
        )
        fixed = re.sub(
            r'(<(?:p|div)[^>]*class=["\'][^"\']*(?:address|location)[^"\']*["\'][^>]*>)(.*?)(</(?:p|div)>)',
            rf'\1{location_clean}\3',
            fixed,
            count=1,
            flags=re.I | re.S,
        )

    if is_medical_domain:
        category_list = categories[:4]
        services_summary = ", ".join(category_list[:-1]) + (f", and {category_list[-1]}" if len(category_list) > 1 else (category_list[0] if category_list else "patient care"))
        hero_copy = (
            f"Trusted doctor-led clinic providing {services_summary} for patients and families."
            if services_summary else
            "Trusted doctor-led clinic providing consultations, diagnostics guidance, and compassionate patient care."
        )
        meta_copy = (
            f"{name} is a doctor-led clinic offering {services_summary} with patient-first medical care."
            if services_summary else
            f"{name} is a doctor-led clinic offering consultations, diagnostics guidance, and patient-first care."
        )
        fixed = re.sub(
            r'(<meta\s+name=["\']description["\']\s+content=["\'])([^"\']*)(["\'])',
            rf'\1{meta_copy}\3',
            fixed,
            count=1,
            flags=re.I,
        )
        fixed = re.sub(
            r'(<section[^>]*class=["\'][^"\']*hero[^"\']*["\'][^>]*>.*?<p>)(.*?)(</p>)',
            rf'\1{hero_copy}\3',
            fixed,
            count=1,
            flags=re.I | re.S,
        )
        fixed = _replace_section_copy(
            fixed,
            "about-us",
            heading="About Our Clinic",
            subheading="Compassionate, patient-first care",
            description=f"{name} delivers evidence-based consultations, preventive care, and follow-up support tailored to each patient.",
        )
        fixed = _replace_section_copy(
            fixed,
            "services",
            heading="Clinical Services",
            subheading="Care aligned with your health needs",
            description=hero_copy,
        )
        fixed = _replace_section_copy(
            fixed,
            "resources",
            heading="Patient Information",
            subheading="Guidance before and after your visit",
            description="Find clear next steps, appointment guidance, and patient education that support ongoing clinical care.",
        )
        fixed = _replace_section_copy(
            fixed,
            "contact",
            heading="Contact Our Clinic",
            subheading="Book care or ask a clinical question",
            description=f"Reach {name} for appointments, follow-up visits, and general clinical enquiries.",
        )
        fixed = _replace_section_copy(
            fixed,
            "booknow",
            heading="Book an Appointment",
            subheading="Request your visit with our clinic",
            description=f"Schedule a consultation with {name} and receive a booking reference right away.",
        )

        generic_replacements = [
            (r"Simplify Your Everyday Connections", name or "Our Clinic"),
            (r"Reliable services tailored to fit your lifestyle and business needs\. Experience seamless support from start to finish\.", hero_copy),
            (r"Personal Support", category_list[0] if len(category_list) > 0 else "General Consultation"),
            (r"Business Solutions", category_list[1] if len(category_list) > 1 else "Preventive Care"),
            (r"Educational Resources", category_list[2] if len(category_list) > 2 else "Patient Education"),
            (r"Get Personal Support", "Book Consultation"),
            (r"Explore Business Solutions", "Learn About Treatment"),
            (r"Browse Resources", "Patient Information"),
            (r"Book Now", "Book Appointment"),
            (r"Get Started", "Book Appointment"),
            (r"Learn More", "View Services"),
            (r"connectivity", "clinical"),
            (r"business needs", "health needs"),
            (r"business tools", "medical support"),
            (r"support or consultation", "consultation or follow-up care"),
        ]
        for pattern, replacement in generic_replacements:
            fixed = re.sub(pattern, replacement, fixed, flags=re.I)

        services_match = re.search(
            r'(<section[^>]*id=["\']services["\'][^>]*>)(.*?)(</section>)',
            fixed,
            re.I | re.S,
        )
        if services_match and category_list:
            inner = services_match.group(2)
            card_pattern = re.compile(
                r'(<div class="card-content">\s*<h3>)(.*?)(</h3>\s*<p>)(.*?)(</p>\s*<button[^>]*>)(.*?)(</button>)',
                re.S,
            )
            counter = {"value": 0}

            def _rewrite_service_card(match: re.Match) -> str:
                idx = counter["value"]
                counter["value"] += 1
                if idx >= len(category_list):
                    return match.group(0)
                category = category_list[idx]
                description = f"Consult with our clinicians about {category.lower()} and receive clear diagnosis, treatment, and follow-up guidance."
                button = "Book Appointment"
                return f"{match.group(1)}{category}{match.group(3)}{description}{match.group(5)}{button}{match.group(7)}"

            inner = card_pattern.sub(_rewrite_service_card, inner)
            fixed = fixed[:services_match.start(2)] + inner + fixed[services_match.end(2):]

    if not enable_booking_form:
        # Remove booking/order form sections and booking/order-focused navigation when prefix is not provided.
        fixed = re.sub(
            r'<section[^>]*id=["\'](?:booknow|booking|book-appointment|book-appointment-form|order-form|booking-form)["\'][^>]*>.*?</section>',
            '',
            fixed,
            flags=re.I | re.S,
        )
        fixed = re.sub(
            r'<a[^>]*href=["\']#[^"\']*(?:book|booking|order)[^"\']*["\'][^>]*>.*?</a>',
            '',
            fixed,
            flags=re.I | re.S,
        )
        fixed = re.sub(
            r'<a[^>]*>\s*<button[^>]*>\s*[^<]*(?:book|booking|order)[^<]*</button>\s*</a>',
            '',
            fixed,
            flags=re.I | re.S,
        )
        fixed = re.sub(
            r'<button[^>]*>\s*[^<]*(?:book|booking|order now)[^<]*</button>',
            '',
            fixed,
            flags=re.I | re.S,
        )
        fixed = re.sub(
            r'<form[^>]*(?:id|class|name|action)=["\'][^"\']*(?:book|booking|order)[^"\']*["\'][^>]*>.*?</form>',
            '',
            fixed,
            flags=re.I | re.S,
        )
        fixed = re.sub(r'\n{3,}', '\n\n', fixed)

    # Ensure product list exists when categories are present in spec.
    fixed = inject_products_section(fixed, categories)
    # Persist responsive CSS so pages are device-ready without the editor runtime.
    fixed = _ensure_responsive_css(fixed)
    return fixed

def generate_static_fallback(
    user_requirements: str,
    theme_key: str = "modern",
    classification_label: str = "",
    classification_services: list | None = None,
) -> str:
    """Generate a content-rich static HTML website when no API key is available."""
    import re
    import urllib.parse
    from agents.crew import THEMES  # If THEMES is not yet modularized, keep this import

    t = THEMES.get(theme_key, THEMES["modern"])

    biz_name_match = re.search(r'WEBSITE NAME:\s*(.+)', user_requirements)
    biz_name = biz_name_match.group(1).strip() if biz_name_match else "Business Name"

    nav_links = []
    nav_header_match = re.search(r'NAVIGATION \(use exactly these items.*?\):\s*(.+)', user_requirements)
    if nav_header_match:
        nav_links = [n.strip() for n in nav_header_match.group(1).split('|') if n.strip()]

    logo_match = re.search(r'Brand Logo URL:\s*(https?://\S+)', user_requirements)
    logo_url = logo_match.group(1) if logo_match else ""

    site_images = [m.group(1) for m in re.finditer(r'(?m)^\s+\d+\. (https?://\S+)', user_requirements)]
    cats_raw = re.findall(r'^\s*- (.+?)(?:\n|$)', user_requirements, re.M)
    cats = []
    for c in cats_raw:
        val = c.strip()
        low = val.lower()
        if not val or len(val) >= 60 or val.startswith('='):
            continue
        if low.startswith('classification key:') or low.startswith('classification label:'):
            continue
        cats.append(val)
    cats = cats[:8] or ["Products", "Services", "Gallery", "Special Offers"]

    loc_match = re.search(r'Business Location:\s*(.+)', user_requirements)
    location = loc_match.group(1).strip() if loc_match else "123 Main Street, New York, NY 10001, USA"
    location = re.sub(r"\s+", " ", location).strip(" ,;")
    location_lines = [line.strip() for line in re.split(r"[\n;]", location) if line.strip()]
    location = location_lines[0] if location_lines else location
    map_query = urllib.parse.quote_plus(location)

    email_match = re.search(r'Business Email:\s*(\S+)', user_requirements)
    email = email_match.group(1) if email_match else f"info@{biz_name.lower().replace(' ', '')}.com"
    phone_match = re.search(r'Business Phone:\s*(\S+)', user_requirements)
    phone = phone_match.group(1) if phone_match else "+1-555-000-0000"
    prefix_match = re.search(r'Reference Prefix:\s*([A-Z\-]+)', user_requirements)
    prefix = prefix_match.group(1) if prefix_match else "ORD"

    niche_kw = cats[0].lower().replace(' ', ',') if cats else 'business'
    hero_bg = site_images[0] if site_images else f"https://source.unsplash.com/featured/1400x900/?{niche_kw}"
    desc_match = re.search(r'Business Description:\s*(.+?)(?:\n\n|\Z)', user_requirements, re.S)
    description = desc_match.group(1).strip() if desc_match else user_requirements[:200]

    classification_label = (classification_label or "").strip()
    if not classification_label:
        classification_match = re.search(r'Classification Label:\s*(.+)', user_requirements)
        if classification_match:
            classification_label = classification_match.group(1).strip()
        elif re.search(r'classification\s*[:=]\s*', user_requirements, re.I):
            alt_match = re.search(r'classification\s*[:=]\s*(.+)', user_requirements, re.I)
            if alt_match:
                classification_label = alt_match.group(1).strip()
        elif re.search(r'classification label', user_requirements, re.I):
            alt_match = re.search(r'classification label\s*(.+)', user_requirements, re.I)
            if alt_match:
                classification_label = alt_match.group(1).strip()

    services = list(classification_services or [])
    if not services:
        services_match = re.search(r'Classification Services:\s*(.+)', user_requirements)
        if services_match:
            services = [s.strip() for s in services_match.group(1).split(',') if s.strip()]
    services = services[:4]

    primary = t.get("primary", "#667eea")
    secondary = t.get("secondary", "#764ba2")
    accent = t.get("accent", "#f093fb")
    bg = t.get("bg", "#f5f7fa")
    text = t.get("text", "#2d3748")
    font_body = t.get("font_body", "'Inter', sans-serif")
    font_heading = t.get("font_heading", "'Poppins', sans-serif")
    gradient = t.get("gradient", f"linear-gradient(135deg, {primary} 0%, {secondary} 100%)")
    radius = t.get("radius", "12px")
    shadow = t.get("shadow", "0 4px 20px rgba(0,0,0,.08)")

    nav_html = ""
    if nav_links:
        nav_items = "".join(
            f"<li><a href='#{item.lower().replace(' ', '-')}' style='text-decoration:none;color:{primary};font-weight:600;font-size:1.1rem;'>{item}</a></li>"
            for item in nav_links
        )
        nav_html = f"<nav style='text-align:center;margin:24px 0 32px 0;'><ul style='display:inline-flex;gap:32px;list-style:none;padding:0;margin:0;'>{nav_items}</ul></nav>"

    sections_html = "".join(
        f"<section id='{cat.lower().replace(' ', '-')}' style='padding:56px 0 40px 0;text-align:center;'><h3 style='font-size:1.5rem;font-weight:600;color:{primary};margin-bottom:12px;'>{cat}</h3><p style='max-width:600px;margin:0 auto 0 auto;color:{text};font-size:1.08rem;'>Explore our {cat.lower()} and discover more.</p></section>"
        for cat in cats
    )

    services_html = ""
    if services:
        service_items = "".join(f"<li>{svc}</li>" for svc in services)
        services_html = (
            f"<div style='margin-top:24px;padding:20px;border-radius:{radius};background:rgba(255,255,255,0.9);max-width:700px;margin-left:auto;margin-right:auto;'>"
            f"<h3 style='font-size:1.1rem;font-weight:700;margin:0 0 12px 0;color:{primary};'>Suggested services</h3>"
            f"<ul style='margin:0;padding-left:20px;color:{text};text-align:left;'>{service_items}</ul></div>"
        )

    logo_html = f"<img src='{logo_url}' alt='Logo' style='height:64px;margin-bottom:8px;'/>" if logo_url else ""

    return f"""
    <!DOCTYPE html>
    <html lang='en'>
    <head>
        <meta charset='UTF-8'>
        <meta name='viewport' content='width=device-width, initial-scale=1.0'>
        <title>{biz_name}</title>
        <style>
        :root {{
            --primary: {primary};
            --secondary: {secondary};
            --accent: {accent};
            --bg: {bg};
            --text: {text};
            --body-font: {font_body};
            --heading-font: {font_heading};
            --radius: {radius};
            --shadow: {shadow};
            --gradient: {gradient};
        }}
        body {{
            margin: 0;
            padding: 0;
            font-family: var(--body-font);
            background: var(--bg);
            color: var(--text);
        }}
        h1, h2, h3 {{
            font-family: var(--heading-font);
        }}
        .join-community-section {{
            background: var(--gradient);
            padding: 64px 0 60px 0;
            text-align: center;
            position: relative;
        }}
        .join-community-section h2 {{
            color: #fff;
            font-size: 1.5rem;
            font-weight: 700;
            margin-bottom: 12px;
        }}
        .join-community-section p {{
            color: #fff;
            font-size: 1rem;
            margin-bottom: 32px;
            opacity: 0.95;
        }}
        .join-community-form {{
            background: #fff;
            border-radius: 16px;
            box-shadow: var(--shadow);
            display: inline-block;
            padding: 36px 32px 32px 32px;
            max-width: 400px;
            width: 100%;
        }}
        .join-community-form input[type="email"] {{
            border: none;
            border-radius: 6px;
            padding: 12px 16px;
            font-size: 1rem;
            width: 70%;
            margin-bottom: 18px;
            outline: none;
            background: #f5f7fa;
            color: #333;
        }}
        .join-community-form button {{
            background: var(--accent);
            color: #fff;
            border: none;
            border-radius: var(--radius);
            padding: 12px 32px;
            font-size: 1rem;
            font-weight: 700;
            cursor: pointer;
            transition: background 0.2s;
        }}
        .join-community-form button:hover {{
            filter: brightness(0.95);
        }}
        @media (max-width: 600px) {{
            .join-community-form {{
                padding: 24px 10px;
                max-width: 98vw;
            }}
            .join-community-section {{
                padding: 40px 0 40px 0;
            }}
        }}
        </style>
    </head>
    <body style='margin:0;padding:0;'>
        <div style='text-align:center;margin:32px 0 0 0;'>{logo_html}</div>
        <h1 style='text-align:center;font-size:2.2rem;margin:8px 0 0 0;color:{primary};'>{biz_name}</h1>
        <p style='text-align:center;color:{text};margin:8px 0 0 0;'>Theme: {t['label']} · Classification: {classification_label or 'General'}</p>
        {nav_html}
        <section style='background:var(--gradient);color:#fff;padding:64px 0 48px 0;text-align:center;'>
            <h2 style='font-size:2rem;font-weight:700;margin-bottom:18px;'>{description}</h2>
            <img src='{hero_bg}' alt='Hero Image' style='max-width:90vw;width:600px;border-radius:18px;box-shadow:var(--shadow);margin:32px auto 0 auto;display:block;'>
            {services_html}
        </section>
        {sections_html}
        <section class='join-community-section'>
            <h2>Join Our Community</h2>
            <p>Join our community and receive writing tips, updates on workshops, and exclusive content straight to your inbox.</p>
            <form class='join-community-form'>
                <input type='email' placeholder='Your email address' required>
                <button type='submit'>Subscribe</button>
            </form>
        </section>
        <footer style='background:#222;color:#fff;text-align:center;padding:32px 0 16px 0;margin-top:0;'>
            <div style='margin-bottom:18px;'>
                <span style='margin:0 18px;font-size:1.3rem;'>📱</span>
                <span style='margin:0 18px;font-size:1.3rem;'>🦜</span>
                <span style='margin:0 18px;font-size:1.3rem;'>📷</span>
                <span style='margin:0 18px;font-size:1.3rem;'>🔗</span>
            </div>
            <div style='font-size:.95rem;opacity:.85;'>© 2026 {biz_name}. All rights reserved.</div>
        </footer>
    </body>
    </html>
    """
def sync_legacy_entrypoint(site_dir: str, html_code: str) -> None:
    """Legacy entrypoint sync is no longer needed with root-level legacy output."""
    return

def write_output_target_scaffold(site_dir: str, output_target: str, html_code: str) -> None:
    """Create target-specific project scaffolds alongside generated HTML."""
    import os
    target = (output_target or "legacy").strip().lower()
    if target == "legacy":
        return
    artifacts_dir = os.path.join(site_dir, "artifacts", target)
    os.makedirs(artifacts_dir, exist_ok=True)
    staging_note = (
        "The generated site is organized under the staging folder alongside "
        "separate assets/css, assets/js, assets/images, assets/audio, and "
        "assets/video directories."
    )
    if target == "php":
        php_index = os.path.join(artifacts_dir, "index.php")
        with open(php_index, "w", encoding="utf-8") as f:
            f.write("<?php\n// Generated by Agentic Builder\n?>\n")
            f.write(html_code)
        return
    if target == "react":
        files = {
            "package.json": """{\n  \"name\": \"agentic-site-react\",\n  \"private\": true,\n  \"version\": \"0.1.0\",\n  \"type\": \"module\",\n  \"scripts\": {\n    \"dev\": \"vite\",\n    \"build\": \"vite build\",\n    \"preview\": \"vite preview\"\n  },\n  \"dependencies\": {\n    \"react\": \"^18.3.1\",\n    \"react-dom\": \"^18.3.1\"\n  },\n  \"devDependencies\": {\n    \"vite\": \"^5.4.8\"\n  }\n}\n""",
            "index.html": """<!doctype html>\n<html lang=\"en\">\n  <head>\n    <meta charset=\"UTF-8\" />\n    <meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\" />\n    <title>Agentic React Output</title>\n  </head>\n  <body>\n    <div id=\"root\"></div>\n    <script type=\"module\" src=\"/src/main.jsx\"></script>\n  </body>\n</html>\n""",
            "src/main.jsx": """import React from 'react';\nimport ReactDOM from 'react-dom/client';\nimport App from './App.jsx';\n\nReactDOM.createRoot(document.getElementById('root')).render(<App />);\n""",
            "src/App.jsx": """export default function App() {\n  return (\n    <main style={{padding: '24px', fontFamily: 'Arial, sans-serif'}}>\n      <h1>Agentic Build Output (React)</h1>\n      <p>""" + staging_note + """ Edit the staged index.html for page-level customization.</p>\n    </main>\n  );\n}\n""",
        }
    elif target == "vue":
        files = {
            "package.json": """{\n  \"name\": \"agentic-site-vue\",\n  \"private\": true,\n  \"version\": \"0.1.0\",\n  \"type\": \"module\",\n  \"scripts\": {\n    \"dev\": \"vite\",\n    \"build\": \"vite build\",\n    \"preview\": \"vite preview\"\n  },\n  \"dependencies\": {\n    \"vue\": \"^3.5.11\"\n  },\n  \"devDependencies\": {\n    \"@vitejs/plugin-vue\": \"^5.1.4\",\n    \"vite\": \"^5.4.8\"\n  }\n}\n""",
            "index.html": """<!doctype html>\n<html lang=\"en\">\n  <head>\n    <meta charset=\"UTF-8\" />\n    <meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\" />\n    <title>Agentic Vue Output</title>\n  </head>\n  <body>\n    <div id=\"app\"></div>\n    <script type=\"module\" src=\"/src/main.js\"></script>\n  </body>\n</html>\n""",
            "vite.config.js": """import { defineConfig } from 'vite';\nimport vue from '@vitejs/plugin-vue';\n\nexport default defineConfig({ plugins: [vue()] });\n""",
            "src/main.js": """import { createApp } from 'vue';\nimport App from './App.vue';\n\ncreateApp(App).mount('#app');\n""",
            "src/App.vue": """<template>\n  <main style=\"padding:24px;font-family:Arial,sans-serif\">\n    <h1>Agentic Build Output (Vue)</h1>\n    <p>""" + staging_note + """ Edit the staged index.html for page-level customization.</p>\n  </main>\n</template>\n""",
        }
    else:
        readme = os.path.join(artifacts_dir, "README.txt")
        with open(readme, "w", encoding="utf-8") as f:
            f.write(
                "Target scaffold is not defined yet. Use index.html in this staging folder as the generated output, "
                "with linked assets kept under the organized assets subfolders.\n"
            )
        return
    for rel, content in files.items():
        abs_path = os.path.join(artifacts_dir, rel)
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        with open(abs_path, "w", encoding="utf-8") as f:
            f.write(content)

def create_website_crew(
    theme_key: str = "modern",
    classification: str = "generic",
    classification_label: str = "Generic",
    classification_group: str = "general",
    build_mode: str = "agentic_only",
    output_target: str = "legacy",
):
    """Create and configure the website builder crew with a 3-task pipeline."""
    from agents.crew import THEMES, designer_agent, theme_agent, Task, Crew, Process, settings
    t = THEMES.get(theme_key, THEMES["modern"])
    theme_spec_block = f"""
=== THEME_SPEC (LOCKED — do not deviate) ===
Theme Name:       {t['label']}
Primary Colour:   {t['primary']}
Secondary Colour: {t['secondary']}
Accent Colour:    {t['accent']}
Background:       {t['bg']}
Text Colour:      {t['text']}
Heading Font:     {t['font_heading']}
Body Font:        {t['font_body']}
Border Radius:    {t['radius']}
Shadow:           {t['shadow']}
Hero Gradient:    {t['gradient']}

Mapping:
  --primary   → {t['primary']}   (navbar bg, section headings, key UI)
  --secondary → {t['secondary']}  (hover states, sub-headings)
  --accent    → {t['accent']}   (all buttons and CTAs)
  --bg        → {t['bg']}     (page background)
  --text      → {t['text']}     (all body text)
  font-heading → {t['font_heading']} (every h1/h2/h3)
  font-body    → {t['font_body']} (paragraphs, labels, nav)
  border-radius → {t['radius']} (cards, buttons, inputs)
  box-shadow   → {t['shadow']} (cards, sections)
  hero/gradient → {t['gradient']}
==========================================
"""
    fact_lock_block = """
=== SOURCE OF TRUTH (NON-NEGOTIABLE) ===
1. The WEBSITE BUILD SPECIFICATION and explicit user-provided business facts are the highest-priority source of truth.
2. Reference sites, scraped content, and web research are secondary and may only inform structure, terminology, and visual style.
3. If any lower-priority source conflicts with the WEBSITE BUILD SPECIFICATION, ignore the lower-priority source.

Locked facts that must be preserved exactly when present in the input:
- website/business name
- industry/profession/niche
- email, phone, and location
- navigation labels and order
- category, service, product, and model names
- CTA mode (informational vs ecommerce)

Forbidden behavior:
- Do NOT invent or substitute another brand or company name.
- Do NOT switch to a different industry, audience, or business type.
- Do NOT replace exact services/categories with generic unrelated alternatives.
- Do NOT let reference-site branding, cities, contacts, or offers leak into the final output.
- Do NOT invent testimonials, customer names, opening hours, certifications, company history, or other business facts. Omit details that were not supplied.
- Image subjects and alt text must match their surrounding content. Do not present reference images as unrelated products.
- Use a logo image only when an explicit Business Logo URL was provided; otherwise show the business name as text.
=========================================
"""
    classification_note = (
        f"AUDIENCE/CLASSIFICATION KEY: {classification.upper()}\n"
        f"AUDIENCE/CLASSIFICATION LABEL: {classification_label.upper()}\n"
        f"AUDIENCE/CLASSIFICATION GROUP: {classification_group.upper()}\n"
        "Tailor all content, CTA labels, navigation, section types, trust signals, and information architecture to this profile.\n\n"
        f"BUILD MODE: {build_mode.upper()}\n"
        f"OUTPUT TARGET: {output_target.upper()}\n\n"
    )
    design_task = Task(
        description=classification_note + fact_lock_block + """Build specification:
        {user_requirements}

        Based on the user's requirements, produce a STRUCTURED CONTENT PLAN for the website.

        First, silently extract the locked business facts from the WEBSITE BUILD SPECIFICATION and keep them consistent through the entire plan.
        If any reference content conflicts with those locked facts, ignore the conflicting reference content.

        Include ALL of the following — with NO colour, font, or CSS decisions:

        1. SITE IDENTITY: Business name, tagline, brand voice (1–2 sentences)
        2. NAVIGATION: Ordered list of nav items
        3. HERO: Headline, sub-headline, primary CTA label, secondary CTA label,
           Unsplash keyword for hero background image
        4. SECTIONS (for each section provide):
           - Section ID and heading
           - Sub-heading
           - Body copy (2–4 sentences)
           - Content items (cards/list entries) with: title, description (2 sentences),
             Unsplash image keyword
        5. CONTACT DETAILS: Supplied address, phone, email, and opening hours only
                6. BOOKING/ORDER FORM (CONDITIONAL):
                     - ONLY include this section if the WEBSITE BUILD SPECIFICATION contains
                         an explicit "Order/Booking Reference Prefix".
                     - If enabled, provide form fields with types/placeholders and describe
                         booking reference prefix usage (e.g. BK-, ORD-, RES-).
                     - If disabled, omit booking/order form content entirely.
        7. TESTIMONIALS: Include only genuine reviews supplied in the specification; otherwise omit this section.
        8. FOOTER: Column headings, quick links, social platforms, newsletter sign-up copy
        9. SEO: Page title tag, meta description

        CRITICAL: Do NOT write any HTML, CSS, hex codes, font names, or style descriptions.
        Output clean structured text only.""",
        agent=designer_agent,
        expected_output=(
            "Structured content plan: site identity, nav, hero, sections with copy and Unsplash keywords, "
            "contact details, booking form fields, testimonials, footer content, SEO meta. No HTML or CSS."
        ),
    )
    theme_task = Task(
        description=f"""{classification_note}{fact_lock_block}Build specification:
        {{user_requirements}}

        You will receive a structured CONTENT PLAN from the previous task.

        Before writing HTML, preserve the locked facts exactly as provided in the WEBSITE BUILD SPECIFICATION.
        The final HTML must match the requested business identity and domain even if the CONTENT PLAN or any reference material drifted.

        Apply it to produce a COMPLETE, single-file HTML/CSS/JS website using ONLY the tokens
        in the THEME_SPEC block below. Every visual decision must come from THEME_SPEC.

{theme_spec_block}

        MANDATORY sections (all must appear with real content — no placeholder comments):
        1. Sticky navbar: logo (business name), nav links, accent-coloured CTA button
        2. Hero: full-width gradient background (use gradient from THEME_SPEC), H1, tagline, two CTAs
        3. Services/Categories: card grid — each card has Unsplash image, heading, description, button
        4. About / Brand Story section
        5. Testimonials: only if genuine reviews were supplied
        6. Contact & Location: supplied address, phone, email, opening hours, and matching map only
          7. Booking/Order form (CONDITIONAL):
              Include this section ONLY if an explicit "Order/Booking Reference Prefix"
              exists in the WEBSITE BUILD SPECIFICATION. If absent, omit booking/order
              sections, booking/order nav links, and booking/order CTAs.
        8. Footer: address, social icons, newsletter input, auto copyright year
          9. Mobile responsive with hamburger menu, smooth scroll, IntersectionObserver scroll-reveal.
              Use a button with class "hamburger", aria-controls="navbar", aria-expanded="false",
              and three visible span bars. Put navigation links inside nav id="navbar".
              Toggle the "open" class on that nav and keep aria-expanded in sync; close the menu
              when a navigation link is selected or Escape is pressed.

        CSS rules:
        - Declare :root variables matching THEME_SPEC tokens
        - Import required Google Fonts for both heading and body fonts
        - Use var(--primary), var(--accent) etc. throughout — never hardcode hex values
        - Buttons always use accent colour background and match the border-radius token

        Output the COMPLETE valid HTML file. All CSS in <style>, all JS in <script>.""",
        agent=theme_agent,
        expected_output=(
            "Complete single-file HTML website using only the THEME_SPEC colours and fonts, "
            "all sections populated with real content, Unsplash images, booking form, contact section."
        ),
        context=[design_task],
    )
    crew = Crew(
        agents=[designer_agent, theme_agent],
        tasks=[design_task, theme_task],
        process=Process.sequential,
        verbose=settings.VERBOSE_MODE,
    )
    return crew

def build_website(
    user_requirements: str,
    project_name: str = "",
    theme_key: str = "modern",
    classification: str = "generic",
    classification_label: str = "Generic",
    classification_group: str = "general",
    build_mode: str = "agentic_only",
    output_target: str = "legacy",
    reference_images: list = None,
    website_id: str = "",
) -> dict:
    """
    Build a website based on user requirements.
    Falls back to a static template when OPENAI_API_KEY is not configured.
    The generated files are saved to output/<project-slug>/ automatically.
    """
    import os, re, time, hashlib
    import requests
    from urllib.parse import urlparse
    from agents.crew import logger, settings, _with_retry, _MAX_RETRIES
    from agents.requirements_analyst import CLASSIFICATION_ALIASES, CLASSIFICATION_SERVICES
    from tools.html_generator import generate_html
    from .wb_websitebuilder import (
        enforce_generated_html_spec,
        generate_static_fallback,
        write_output_target_scaffold,
        sync_legacy_entrypoint,
        create_website_crew,
    )
    trace_id = str(os.urandom(8).hex())[:8]
    t0 = time.time()
    fallback_services = []
    if classification:
        normalized = CLASSIFICATION_ALIASES.get(classification, classification)
        fallback_services = CLASSIFICATION_SERVICES.get(normalized, CLASSIFICATION_SERVICES.get("generic", []))[:4]

    logger.info("[%s] ▶ build_website START  project=%r  ai=%s  mode=%s  target=%s",
                trace_id, project_name or "(auto)",
                "enabled" if settings.OPENAI_API_KEY else "disabled (fallback)",
                build_mode, output_target)
    logger.debug("[%s] Theme selection: theme_key=%r", trace_id, theme_key)
    if not project_name:
        project_name = " ".join(user_requirements.split()[:5]).title()
    if not settings.OPENAI_API_KEY:
        logger.warning("[%s] ⚠  No OPENAI_API_KEY — generating static fallback", trace_id)
        t1 = time.time()
        html_code = generate_static_fallback(
            user_requirements,
            theme_key=theme_key,
            classification_label=classification_label,
            classification_services=fallback_services,
        )
        html_code = _ensure_responsive_css(html_code)
        filepath = generate_html({}, html_code, project_name, page_name="index", output_target=output_target)
        # Reuse the exact directory chosen by generate_html during this run.
        site_dir = os.path.dirname(filepath)
        write_output_target_scaffold(site_dir, output_target, html_code)
        sync_legacy_entrypoint(site_dir, html_code)
        logger.info("[%s] ✅ static fallback saved to %s  (%.1fs)", trace_id, site_dir, time.time()-t0)
        return {
            "status": "success",
            "result": html_code,
            "output_dir": site_dir,
            "index": filepath,
            "requirements": user_requirements,
            "fallback": True,
            "trace_id": trace_id,
        }
    logger.info("[%s] 🧠 Kicking off CrewAI pipeline… theme=%s classification=%s group=%s target=%s", trace_id, theme_key, classification_label, classification_group, output_target)
    crew = create_website_crew(
        theme_key=theme_key,
        classification=classification,
        classification_label=classification_label,
        classification_group=classification_group,
        build_mode=build_mode,
        output_target=output_target,
    )
    logger.debug("[%s] Crew created with theme: %r", trace_id, theme_key)
    t1 = time.time()
    try:
        result = _with_retry(
            crew.kickoff,
            inputs={
              "user_requirements": user_requirements,
              "project_name": project_name,
              "classification": classification,
              "classification_label": classification_label,
              "classification_group": classification_group,
              "build_mode": build_mode,
              "output_target": output_target,
            },
            trace_id=trace_id,
        )
    except Exception as exc:
        logger.error("[%s] ❌ CrewAI failed after %d retries: %s — falling back to static", trace_id, _MAX_RETRIES, exc)
        html_code = generate_static_fallback(
            user_requirements,
            theme_key=theme_key,
            classification_label=classification_label,
            classification_services=fallback_services,
        )
        html_code = _ensure_responsive_css(html_code)
        filepath = generate_html({}, html_code, project_name, page_name="index", output_target=output_target)
        # Reuse the exact directory chosen by generate_html during this run.
        site_dir = os.path.dirname(filepath)
        write_output_target_scaffold(site_dir, output_target, html_code)
        sync_legacy_entrypoint(site_dir, html_code)
        return {
            "status": "fallback",
            "result": html_code,
            "output_dir": site_dir,
            "index": filepath,
            "requirements": user_requirements,
            "fallback": True,
            "error": str(exc),
            "trace_id": trace_id,
        }
    logger.info("[%s] 🎨 CrewAI finished in %.1fs — saving output", trace_id, time.time()-t1)
    html_code = str(result)
    html_code = html_code.strip()
    if html_code.startswith("```"):
        html_code = re.sub(r'^```[a-zA-Z]*\n?', '', html_code)
        html_code = re.sub(r'\n?```\s*$', '', html_code)
        html_code = html_code.strip()
    html_code = enforce_generated_html_spec(html_code, user_requirements, website_id=website_id)
    design_spec = {'css': {}, 'js': {}, 'images': {}, 'audio': {}, 'video': {}}
    css_matches = list(re.finditer(r'<style[^>]*>(.*?)</style>', html_code, re.DOTALL | re.IGNORECASE))
    logger.info(f"Found {len(css_matches)} <style> blocks in HTML.")
    for i, m in enumerate(css_matches):
        css_content = m.group(1).strip()
        if css_content:
            fname = f"main{i+1}.css" if i > 0 else "main.css"
            design_spec['css'][fname] = css_content
            logger.info(f"Extracted CSS: {fname} ({len(css_content)} bytes)")
        html_code = html_code.replace(m.group(0), f'<link rel="stylesheet" href="assets/css/{fname}">')
    js_matches = list(re.finditer(r'<script[^>]*>(.*?)</script>', html_code, re.DOTALL | re.IGNORECASE))
    logger.info(f"Found {len(js_matches)} <script> blocks in HTML.")
    for i, m in enumerate(js_matches):
        if re.search(r'<script[^>]*\bsrc\s*=', m.group(0), re.I):
            continue
        js_content = m.group(1).strip()
        if not js_content:
            continue
        fname = f"main{i+1}.js" if i > 0 else "main.js"
        design_spec['js'][fname] = js_content
        logger.info(f"Extracted JS: {fname} ({len(js_content)} bytes)")
        html_code = html_code.replace(m.group(0), f'<script src="assets/js/{fname}"></script>')
    image_matches = list(re.finditer(r'<img\b[^>]*\bsrc=["\']([^"\'>]+)["\'][^>]*>', html_code, re.IGNORECASE))
    logger.info(f"Found {len(image_matches)} <img> tags in HTML.")
    _ref_imgs = list(reference_images) if reference_images else []
    url_to_fname = {}
    for m in image_matches:
        img_url = m.group(1)
        original_url = img_url
        if re.search(r'\balt=["\'][^"\']*\blogo\b', m.group(0), re.I) and not extract_expected_spec(user_requirements).get("logo_url"):
            html_code = html_code.replace(m.group(0), html.escape(project_name), 1)
            continue
        logger.info(f"Processing image URL: {img_url}")
        if img_url.startswith('http://') or img_url.startswith('https://'):
            if img_url in url_to_fname:
                html_code = html_code.replace(img_url, f"assets/images/{url_to_fname[img_url]}")
                continue
            _is_placeholder = "picsum.photos" in img_url or "unsplash.com" in img_url or "placeholder" in img_url
            if _is_placeholder:
                real_url = _matching_reference_image(m.group(0), _ref_imgs)
                if not real_url:
                    html_code = html_code.replace(m.group(0), "", 1)
                    continue
                logger.info(f"Replacing placeholder {img_url} with reference image {real_url}")
                img_url = real_url
                if img_url in url_to_fname:
                    html_code = html_code.replace(original_url, f"assets/images/{url_to_fname[img_url]}")
                    continue
            parsed = urlparse(img_url)
            base = os.path.basename(parsed.path).strip()
            ext = os.path.splitext(base)[1].lower() if base else ""
            if ext not in {".jpg", ".jpeg", ".png", ".webp", ".gif"}:
                ext = ".jpg"
            digest = hashlib.sha1(img_url.encode("utf-8")).hexdigest()[:12]
            safe_base = re.sub(r"[^a-zA-Z0-9_-]+", "-", os.path.splitext(base)[0]).strip("-")
            if not safe_base or safe_base.isdigit() or len(safe_base) < 3:
                safe_base = "img"
            fname = f"{safe_base}-{digest}{ext}"
            try:
                resp = requests.get(img_url, timeout=5, stream=True)
                logger.info(f"Download status for {img_url}: {resp.status_code}")
                if resp.status_code == 200:
                    content = resp.content
                    design_spec['images'][fname] = content
                    url_to_fname[img_url] = fname
                    logger.info(f"Downloaded image: {fname} ({len(content)} bytes)")
                    html_code = html_code.replace(original_url, f'assets/images/{fname}')
                else:
                    logger.warning(f"Skipping image {img_url}: HTTP {resp.status_code}")
            except Exception as e:
                logger.warning(f"Failed to download image {img_url}: {e}")
    media_matches = list(re.finditer(
      r'<(audio|video|source)\b[^>]*\bsrc=["\']([^"\'>]+)["\']',
      html_code,
      re.IGNORECASE,
    ))
    logger.info(f"Found {len(media_matches)} media tags in HTML.")
    media_url_to_local = {}
    audio_exts = {".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac"}
    video_exts = {".mp4", ".webm", ".mov", ".m4v", ".m3u8", ".ogv"}
    for m in media_matches:
        media_tag = (m.group(1) or "").lower().strip()
        media_url = (m.group(2) or "").strip()
        original_url = media_url
        if not (media_url.startswith('http://') or media_url.startswith('https://')):
            continue
        if media_url in media_url_to_local:
            html_code = html_code.replace(original_url, media_url_to_local[media_url])
            continue
        parsed = urlparse(media_url)
        base = os.path.basename(parsed.path).strip()
        ext = os.path.splitext(base)[1].lower() if base else ""
        if ext in audio_exts or media_tag == "audio":
            bucket = "audio"
            if ext not in audio_exts:
                ext = ".mp3"
        else:
            bucket = "video"
            if ext not in video_exts:
                ext = ".mp4"
        digest = hashlib.sha1(media_url.encode("utf-8")).hexdigest()[:12]
        safe_base = re.sub(r"[^a-zA-Z0-9_-]+", "-", os.path.splitext(base)[0]).strip("-")
        if not safe_base or safe_base.isdigit() or len(safe_base) < 3:
            safe_base = media_tag or bucket
        fname = f"{safe_base}-{digest}{ext}"
        try:
            resp = requests.get(media_url, timeout=8, stream=True)
            logger.info(f"Download status for media {media_url}: {resp.status_code}")
            if resp.status_code == 200:
                content = resp.content
                design_spec[bucket][fname] = content
                local_rel = f"assets/{bucket}/{fname}"
                media_url_to_local[media_url] = local_rel
                logger.info(f"Downloaded {bucket}: {fname} ({len(content)} bytes)")
                html_code = html_code.replace(original_url, local_rel)
            else:
                logger.warning(f"Skipping media {media_url}: HTTP {resp.status_code}")
        except Exception as e:
            logger.warning(f"Failed to download media {media_url}: {e}")
    filepath = generate_html(design_spec, html_code, project_name, page_name="index", output_target=output_target)
    # Reuse the exact directory chosen by generate_html during this run.
    site_dir = os.path.dirname(filepath)
    write_output_target_scaffold(site_dir, output_target, html_code)
    sync_legacy_entrypoint(site_dir, html_code)
    logger.info("[%s] ✅ AI website saved to %s  (total %.1fs)", trace_id, site_dir, time.time()-t0)
    return {
        "status": "success",
        "result": result,
        "output_dir": site_dir,
        "index": filepath,
        "requirements": user_requirements,
        "trace_id": trace_id,
    }
