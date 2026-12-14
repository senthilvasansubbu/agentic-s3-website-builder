# 016 — Advertising Panel: Design and Research

## 1. What is implemented

A new section template, **📢 Advertising Panel**, appears in the *Add New Section* modal (`frontend/dashboard.js`, `SEC_TEMPLATES`). It is a normal section, so it can be inserted between any two sections with the "Insert after section" dropdown.

| Requirement | How it is handled |
|---|---|
| Floating or fixed display | **Display mode** select: *Fixed — between sections* (in-flow block) or *Floating — over the browser window* (fixed to the bottom-right corner; full width at the bottom on phones). |
| Display time 10 s, 15 s, 30 s, 45 s, 1 min | Preset buttons for those five values. |
| Increase or decrease by seconds | `−1s` / `+1s` buttons and a number input (5–600 s). |
| "Display always" checkbox | When checked, the presets, `±1s` buttons, and input are disabled; the ad never auto-hides and its close button is hidden. When unchecked, the time controls are active and the ad hides after the display time. |
| Device-friendly | Floating ads become a bottom sheet on screens ≤ 640 px; images go full width; the close button is a 44 × 44 px touch target; `env(safe-area-inset-bottom)` is respected. |
| Preview | "▶ Preview on page" in the editor shows a floating ad for its display time without changing the saved settings. |

Stored settings are `data-wb-ad-mode`, `data-wb-ad-duration`, and `data-wb-ad-always` on the `<section>`. The CSS and runtime are injected into the staging page only when an ad section exists (`_ensureAdPanelRuntime`), and they are saved into the page HTML with it. No backend change is needed because the staged HTML is stored verbatim (`PUT /websites/{id}/staged-html`).

### Runtime events (for statistics)

The published page emits these events. They are kept in `window.__wbAdEvents`, dispatched as `wb:ad` on `document`, and sent with `navigator.sendBeacon` when the section has `data-wb-ad-track-url`.

- `impression`: the ad was shown (page load).
- `hide`: `reason` is `timeout` or `closed`; `shownMs` is how long it was visible.
- `click`: the CTA link was clicked; `href` is included.

Every event carries `adId`, `mode`, `page`, and `at`. Events are not recorded in the editor.

## 2. Research: how social platforms place ads

Pages were fetched with WebFetch in this session. Some official pages could not be retrieved (HTTP 403/404/402), so those points are marked as unverified.

**Verified**

- **LinkedIn** (business.linkedin.com, ad formats page): Sponsored Content appears in the member feed on desktop, tablet, and mobile. Sponsored Messaging is delivered to LinkedIn Messaging inboxes. Text Ads are desktop-only, pay-per-click. Dynamic Ads are personalised from profile data. Campaign analytics are in Campaign Manager; the page does not list the metrics.
- **Google AdSense** (support.google.com, sticky-ad policy): sticky ads are allowed only on desktop, not on tablet or mobile; only one sticky ad may be visible in the viewport at a time; sticky ads must move only vertically, must not follow the cursor, and must not overlap or crowd content, navigation, scrollbars, or other ads. Sticky formats are 300 px wide or less.

**Not verified in this session** (blocked when fetched; general industry knowledge, please confirm against current docs)

- **Meta (Facebook/Instagram):** Feed, Stories (full-screen vertical with a skip control), Reels, in-stream video, and right-column placements. Reporting breaks results down by placement.
- **X (Twitter):** Promoted posts in the timeline, carousels, video, and takeover placements. Analytics include impressions, engagements, clicks, and video views.
- Anchor and Vignette (interstitial) formats: AdSense help pages were checked, but the specific rules were not retrieved.

### Patterns we borrowed

1. **Clear labelling.** Every ad shows an "Advertisement" label. The panel is marked `role="complementary"`.
2. **Dismissable, but not for "always" placements.** The close control is large and always reachable on touch devices.
3. **One floating ad at a time.** The current design allows one ad per floating section; a page with several floating sections should keep only one visible (see §3).
4. **Never block content on mobile.** Floating ads become a bottom sheet with a height cap so navigation and content stay reachable.
5. **Timed exposure.** Auto-hiding after a set time limits fatigue. Continuous display is the exception, which is why it is a separate, explicit option.

## 3. Suggested design: add, customise, remove, and measure

### 3.1 Add
- Already done: template card, insert-after position, editable copy and image.
- Next: a *Placement rule* option ("every N sections" or "after section X") so an ad can repeat without manual insertion.

### 3.2 Customise
- Fields already editable: headline, body text, image, CTA link and label, mode, display time, display always.
- Suggested additions:
  - **Schedule**: start and end date so campaigns switch on and off automatically.
  - **Frequency cap**: show at most once per visitor per day or session (`sessionStorage` / cookie), so a returning visitor is not annoyed.
  - **Targeting**: show on selected pages (`data-wb-ad-pages="/services,/contact"`) or on mobile only / desktop only.
  - **Pause**: a switch that keeps the ad in the page but does not show it, without deleting it.
  - **Variants**: two or three creatives rotated per impression, which lets you compare CTR.

### 3.3 Remove
- Deleting the section removes the ad. The runtime is removed from the page automatically when no ad sections remain.
- Suggested: a "Pause" switch (above) so an ad can be turned off for a period without losing its settings and statistics.

### 3.4 Statistics

Events already emitted by the runtime are enough to build the core reports. Recommended metrics:

| Metric | Formula | Why it matters |
|---|---|---|
| Impressions | count of `impression` | Reach |
| Clicks | count of `click` | Interest |
| CTR | clicks ÷ impressions | Effectiveness of copy and image |
| Close rate | `hide` with `reason=closed` ÷ impressions | Annoyance signal; high values mean the ad is intrusive |
| Average visible time | mean of `shownMs` | Whether people actually see it |
| Completion rate | `hide` with `reason=timeout` ÷ impressions | Whether the display time is long enough to be read |
| Device split | group by viewport width at impression time | Whether mobile needs a different layout or time |
| Viewability (fixed mode) | `IntersectionObserver` ≥ 50 % visible for ≥ 1 s | Whether a between-sections ad is in view, not just in the DOM |

**Suggested backend** (not built yet):

- Table `ad_events(id, website_id, ad_id, event, mode, page, device, shown_ms, reason, href, created_at)`.
- Endpoint `POST /api/websites/{id}/ad-events` that accepts the beacon payload, validates the event name, and rate-limits by IP. Set `data-wb-ad-track-url` on each ad when the page is published.
- Dashboard view: per-ad cards (impressions, CTR, close rate), a daily line chart, and a table by page and device. The `dataviz` guidance applies to these charts.

**Privacy**: no personal data is needed. Store only aggregated counters. Honour `navigator.doNotTrack` and any consent setting before sending beacons, and document what is collected.

## 4. Known limitations of the current implementation

- Layout (floating corner, mobile bottom sheet) was checked in headless Chromium at 1280 px and 390 px widths. Ad state was also checked in the real dashboard editor (Preview, undo/restore, save).
- Floating ads are positioned relative to the preview window, so in the editor the preview frame must be tall enough (or scrolled into view) to show its bottom-right corner. Preview scrolls the frame into view.
- The statistics backend and dashboard view are not built; events are only emitted on the page.
- Several floating ad sections on one page will each show their own corner panel; the one-at-a-time rule from §2 is not enforced yet.
- Meta and X platform details in §2 are unverified.
