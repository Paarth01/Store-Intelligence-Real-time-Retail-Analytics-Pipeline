import os
import sys
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN

def create_presentation(output_path):
    prs = Presentation()
    # Set 16:9 widescreen layout
    prs.slide_width = Inches(13.33)
    prs.slide_height = Inches(7.5)

    # Color Palette: Deep Premium Dark Theme
    DARK_BG = RGBColor(15, 17, 23)        # #0F1117
    VIOLET = RGBColor(124, 58, 237)      # #7C3AED (Accent)
    VIOLET_LT = RGBColor(157, 101, 245)  # #9D65F5 (Light Accent)
    WHITE = RGBColor(226, 232, 240)      # #E2E8F0 (Text)
    MUTED = RGBColor(148, 163, 184)      # #94A3B8 (Muted)
    GREEN = RGBColor(34, 197, 94)        # #22C55E (Green highlights)

    def apply_background(slide):
        background = slide.background
        fill = background.fill
        fill.solid()
        fill.fore_color.rgb = DARK_BG

    def add_header(slide, title_text, category_text=""):
        if category_text:
            cat_box = slide.shapes.add_textbox(Inches(0.6), Inches(0.4), Inches(10), Inches(0.4))
            cat_tf = cat_box.text_frame
            cat_tf.word_wrap = True
            cat_tf.margin_left = Inches(0)
            cat_tf.margin_top = Inches(0)
            p_cat = cat_tf.paragraphs[0]
            p_cat.text = category_text.upper()
            p_cat.font.size = Pt(11)
            p_cat.font.bold = True
            p_cat.font.color.rgb = VIOLET_LT
            p_cat.font.name = "Arial"
        
        title_box = slide.shapes.add_textbox(Inches(0.6), Inches(0.7), Inches(11.5), Inches(0.8))
        title_tf = title_box.text_frame
        title_tf.word_wrap = True
        title_tf.margin_left = Inches(0)
        title_tf.margin_top = Inches(0)
        p_title = title_tf.paragraphs[0]
        p_title.text = title_text
        p_title.font.size = Pt(28)
        p_title.font.bold = True
        p_title.font.color.rgb = WHITE
        p_title.font.name = "Arial"

    blank_layout = prs.slide_layouts[6] # Blank layout

    # ==========================================
    # SLIDE 1: Title Slide (Hook)
    # ==========================================
    slide1 = prs.slides.add_slide(blank_layout)
    apply_background(slide1)

    title_box = slide1.shapes.add_textbox(Inches(1.0), Inches(2.2), Inches(11.3), Inches(2.0))
    title_tf = title_box.text_frame
    title_tf.word_wrap = True
    
    p_header = title_tf.paragraphs[0]
    p_header.text = "STORE INTELLIGENCE"
    p_header.font.size = Pt(56)
    p_header.font.bold = True
    p_header.font.color.rgb = VIOLET_LT
    p_header.font.name = "Arial"
    
    p_sub = title_tf.add_paragraph()
    p_sub.text = "Bringing Google Analytics Capabilities to Physical Retail Storefronts"
    p_sub.font.size = Pt(22)
    p_sub.font.bold = False
    p_sub.font.color.rgb = WHITE
    p_sub.font.name = "Arial"
    p_sub.space_before = Pt(10)

    p_desc = title_tf.add_paragraph()
    p_desc.text = "Real-Time CCTV-Based Visitor Tracking, Heatmaps, and Conversion Funnels on Commodity Edge Compute."
    p_desc.font.size = Pt(14)
    p_desc.font.color.rgb = MUTED
    p_desc.font.name = "Arial"
    p_desc.space_before = Pt(20)

    footer_box = slide1.shapes.add_textbox(Inches(1.0), Inches(5.8), Inches(11.3), Inches(0.5))
    footer_tf = footer_box.text_frame
    p_foot = footer_tf.paragraphs[0]
    p_foot.text = "Built for Brigade Road, Bangalore (ST1008)  |  Hackathon 2026 Pitch"
    p_foot.font.size = Pt(11)
    p_foot.font.color.rgb = MUTED
    p_foot.font.name = "Arial"

    # ==========================================
    # SLIDE 2: The Problem (Offline Retail Blind Spot)
    # ==========================================
    slide2 = prs.slides.add_slide(blank_layout)
    apply_background(slide2)
    add_header(slide2, "The Physical Retail Blind Spot", "The Challenge")

    # Column 1: Online vs Offline comparison
    left_box = slide2.shapes.add_textbox(Inches(0.6), Inches(2.0), Inches(5.8), Inches(4.5))
    left_tf = left_box.text_frame
    left_tf.word_wrap = True
    
    p_ol_t = left_tf.paragraphs[0]
    p_ol_t.text = "ONLINE COMMERCE: 100% TRACEABLE"
    p_ol_t.font.size = Pt(16)
    p_ol_t.font.bold = True
    p_ol_t.font.color.rgb = GREEN
    p_ol_t.space_after = Pt(12)

    bullets_ol = [
        "Tracks every click, bounce, and scroll in real time.",
        "Clear visibility on funnel drop-offs (shopping cart abandonment).",
        "Deterministic attribution on visual changes and layout tests."
    ]
    for bullet in bullets_ol:
        p = left_tf.add_paragraph()
        p.text = "•  " + bullet
        p.font.size = Pt(14)
        p.font.color.rgb = WHITE
        p.space_after = Pt(10)

    # Column 2: Offline constraints
    right_box = slide2.shapes.add_textbox(Inches(6.8), Inches(2.0), Inches(5.8), Inches(4.5))
    right_tf = right_box.text_frame
    right_tf.word_wrap = True

    p_off_t = right_tf.paragraphs[0]
    p_off_t.text = "PHYSICAL RETAIL: 0% VISIBILITY"
    p_off_t.font.size = Pt(16)
    p_off_t.font.bold = True
    p_off_t.font.color.rgb = VIOLET_LT
    p_off_t.space_after = Pt(12)

    bullets_off = [
        "Silent drop-offs: Store managers only know what sold, not why shoppers left.",
        "Long queue lines causing customer walk-outs (untracked queue abandonment).",
        "Staff ineffectiveness: Employees stay in dead zones instead of active checkout counters.",
        "Visual design decisions are made on gut feeling, not conversion metrics."
    ]
    for bullet in bullets_off:
        p = right_tf.add_paragraph()
        p.text = "•  " + bullet
        p.font.size = Pt(14)
        p.font.color.rgb = WHITE
        p.space_after = Pt(10)

    # ==========================================
    # SLIDE 3: The Solution (CCTV-Based Analytics)
    # ==========================================
    slide3 = prs.slides.add_slide(blank_layout)
    apply_background(slide3)
    add_header(slide3, "Turning Bounding Boxes into Spatial Analytics", "The Solution")

    sol_box = slide3.shapes.add_textbox(Inches(0.6), Inches(2.0), Inches(12.0), Inches(4.5))
    sol_tf = sol_box.text_frame
    sol_tf.word_wrap = True

    features = [
        ("Zero Infrastructure Cost", "Utilizes existing store security CCTV cameras. No new hardware, cameras, or complex installations required."),
        ("Completely Anonymous & Privacy-First", "No facial recognition, biometrics, or personal identifiers. We process trajectories, mapping coordinates entirely anonymously."),
        ("Edge-Compatible Execution", "Optimized to run on standard laptop CPUs. Frame-skipping keeps vision models lightweight and practical on commodity hardware."),
        ("Actionable Real-Time Telemetry", "Feeds live statistics (shoppers, checkout queue lines, heatmap normalization, operational alerts) straight to the store manager.")
    ]

    first = True
    for title, desc in features:
        p_t = sol_tf.paragraphs[0] if first else sol_tf.add_paragraph()
        first = False
        p_t.text = "⚡  " + title
        p_t.font.size = Pt(16)
        p_t.font.bold = True
        p_t.font.color.rgb = VIOLET_LT
        p_t.space_after = Pt(2)
        if not first:
            p_t.space_before = Pt(14)
            
        p_d = sol_tf.add_paragraph()
        p_d.text = desc
        p_d.font.size = Pt(14)
        p_d.font.color.rgb = WHITE
        p_d.space_after = Pt(4)

    # ==========================================
    # SLIDE 4: System Architecture
    # ==========================================
    slide4 = prs.slides.add_slide(blank_layout)
    apply_background(slide4)
    add_header(slide4, "Pipeline Architecture & Data Flow", "Technology")

    arch_box = slide4.shapes.add_textbox(Inches(0.6), Inches(2.0), Inches(12.0), Inches(4.5))
    arch_tf = arch_box.text_frame
    arch_tf.word_wrap = True

    steps = [
        ("1. Edge Capture & Vision Pipeline", "OpenCV streams frames -> YOLOv8n parses bounding boxes -> ByteTrack maintains track IDs across skipping frame intervals."),
        ("2. Stateful Spatial Resolution", "Custom VisitorTracker maps tracks to physical store layout zones (Skin, Makeup, Bath/Body, Billing) and measures real-time dwell times."),
        ("3. High-Throughput Event Ingestion", "EventEmitter produces schema-compliant JSONL events -> batch uploaded to FastAPI REST API with exponential backoff handlers."),
        ("4. Lightweight Database Layer", "FastAPI persists events asynchronously using aiosqlite. Database indexes optimized for instant dashboard aggregate metrics."),
        ("5. Live SSE Dashboard", "Vanilla HTML/CSS/JS dashboard establishes a Server-Sent Events (SSE) connection to push real-time queue depth & live shop traffic.")
    ]

    first = True
    for title, desc in steps:
        p_t = arch_tf.paragraphs[0] if first else arch_tf.add_paragraph()
        first = False
        p_t.text = title
        p_t.font.size = Pt(16)
        p_t.font.bold = True
        p_t.font.color.rgb = GREEN
        p_t.space_after = Pt(2)
        if not first:
            p_t.space_before = Pt(10)
            
        p_d = arch_tf.add_paragraph()
        p_d.text = desc
        p_d.font.size = Pt(13)
        p_d.font.color.rgb = WHITE

    # ==========================================
    # SLIDE 5: Core Innovations
    # ==========================================
    slide5 = prs.slides.add_slide(blank_layout)
    apply_background(slide5)
    add_header(slide5, "Our Three Core Algorithmic Innovations", "Stateful Logic")

    inn_box = slide5.shapes.add_textbox(Inches(0.6), Inches(2.0), Inches(12.0), Inches(4.5))
    inn_tf = inn_box.text_frame
    inn_tf.word_wrap = True

    innovations = [
        ("Centroid Trajectory Re-ID", "Shoppers frequently step out of the doorway (to take a phone call, etc.) and return. Our tracker evaluates last-exit centroids. If Euclidean distance is <= 0.15 within a 30-minute window, the visitor's existing ID is preserved. Avoids visitor count inflation."),
        ("4-Rule Heuristic Staff Classifier", "Store staff walk the floor for hours and visit multiple zones without converting. Our majority-vote classifier filters out employees using 4 parameters: zone frequency, continuous presence > 45 minutes, early entry, and walking speed."),
        ("Time-Window POS Correlation", "POS receipts share no ID with camera tracks, so Store Intelligence matches each visitor's first Billing-zone timestamp to POS transaction times within a 5-minute window. Today this drives the funnel's Purchase stage; the headline conversion rate uses a simpler date-level prototype rule. Accuracy not yet measured.")
    ]

    first = True
    for title, desc in innovations:
        p_t = inn_tf.paragraphs[0] if first else inn_tf.add_paragraph()
        first = False
        p_t.text = "💡  " + title
        p_t.font.size = Pt(16)
        p_t.font.bold = True
        p_t.font.color.rgb = VIOLET_LT
        p_t.space_after = Pt(2)
        if not first:
            p_t.space_before = Pt(12)
            
        p_d = inn_tf.add_paragraph()
        p_d.text = desc
        p_d.font.size = Pt(13)
        p_d.font.color.rgb = WHITE

    # ==========================================
    # SLIDE 6: Dashboard & Core Features
    # ==========================================
    slide6 = prs.slides.add_slide(blank_layout)
    apply_background(slide6)
    add_header(slide6, "The Store Manager's Live Cockpit", "Product & UX")

    dash_box = slide6.shapes.add_textbox(Inches(0.6), Inches(2.0), Inches(12.0), Inches(4.5))
    dash_tf = dash_box.text_frame
    dash_tf.word_wrap = True

    feats = [
        ("Real-Time KPI Cards", "Unique visitors, conversion rate, billing queue depth, and checkout abandonment rate are streamed continuously via Server-Sent Events."),
        ("Visual Conversion Funnels", "Deduplicated shopper-centric funnel (Entry -> Zone Browsing -> Billing Zone -> Purchase) reveals exact bottlenecks in layout friction."),
        ("Dynamic Traffic Heatmaps", "Aggregates zone-level visits and average dwell times, normalizing scores relative to top zones with automatic confidence alerts."),
        ("Active Operational Anomalies", "Runs continuous async queries to detect operational friction (queue line spikes, sudden conversion drops, camera stale feeds).")
    ]

    first = True
    for title, desc in feats:
        p_t = dash_tf.paragraphs[0] if first else dash_tf.add_paragraph()
        first = False
        p_t.text = "⭐  " + title
        p_t.font.size = Pt(16)
        p_t.font.bold = True
        p_t.font.color.rgb = GREEN
        p_t.space_after = Pt(2)
        if not first:
            p_t.space_before = Pt(10)
            
        p_d = dash_tf.add_paragraph()
        p_d.text = desc
        p_d.font.size = Pt(13)
        p_d.font.color.rgb = WHITE

    # ==========================================
    # SLIDE 7: Feasibility & Performance
    # ==========================================
    slide7 = prs.slides.add_slide(blank_layout)
    apply_background(slide7)
    add_header(slide7, "CPU-Only Feasibility & Developer Quality", "Performance")

    perf_box = slide7.shapes.add_textbox(Inches(0.6), Inches(2.0), Inches(12.0), Inches(4.5))
    perf_tf = perf_box.text_frame
    perf_tf.word_wrap = True

    performances = [
        ("Edge Feasibility on standard CPUs", "By utilizing YOLOv8n (nano size, ~6MB) and processing every 3rd frame (skip-3), we reduce inference overhead by 66%. Bounding boxes remain highly stable, allowing fluid processing on standard, commodity laptop CPU hardware."),
        ("Production-Grade SQLite Optimization", "aiosqlite enables asynchronous writes and concurrent reads. Highly optimized composite database indexes support dynamic metrics aggregation without heavy server resources."),
        ("Rigorous Verification Suite", "A comprehensive testing suite composed of 40 pytest unit/integration cases validates Re-ID trajectories, funnels, and alert anomalies. Achieves an impressive 83% overall coverage on API components.")
    ]

    first = True
    for title, desc in performances:
        p_t = perf_tf.paragraphs[0] if first else perf_tf.add_paragraph()
        first = False
        p_t.text = "⚡  " + title
        p_t.font.size = Pt(16)
        p_t.font.bold = True
        p_t.font.color.rgb = VIOLET_LT
        p_t.space_after = Pt(2)
        if not first:
            p_t.space_before = Pt(12)
            
        p_d = perf_tf.add_paragraph()
        p_d.text = desc
        p_d.font.size = Pt(13)
        p_d.font.color.rgb = WHITE

    # ==========================================
    # SLIDE 8: Business Value & ROI
    # ==========================================
    slide8 = prs.slides.add_slide(blank_layout)
    apply_background(slide8)
    add_header(slide8, "Unlocking Massive Value for Store Operators", "Business Case")

    biz_box = slide8.shapes.add_textbox(Inches(0.6), Inches(2.0), Inches(12.0), Inches(4.5))
    biz_tf = biz_box.text_frame
    biz_tf.word_wrap = True

    roi = [
        ("Staff Deployment Optimization", "Anomalies alert managers to register queue spikes in real time. Managers can direct floor staff to registers. Expected impact: fewer checkout abandonments, to be measured in a pilot."),
        ("Data-Driven Merchandising", "Visualizes floor dead zones and customer dwell counts. Merchandisers can A/B test layout effectiveness and shelf positioning similarly to e-commerce websites."),
        ("Direct Marketing Attribution", "Allows managers to run campaigns in specific zones and estimate conversion uplift by comparing foot traffic changes with transaction changes."),
        ("Immediate ROI with Zero Upgrade Cost", "Monetizes existing CCTV investments. Runs on commodity edge systems, removing expensive cloud bandwidth or costly hardware setup fees.")
    ]

    first = True
    for title, desc in roi:
        p_t = biz_tf.paragraphs[0] if first else biz_tf.add_paragraph()
        first = False
        p_t.text = title
        p_t.font.size = Pt(16)
        p_t.font.bold = True
        p_t.font.color.rgb = GREEN
        p_t.space_after = Pt(2)
        if not first:
            p_t.space_before = Pt(10)
            
        p_d = biz_tf.add_paragraph()
        p_d.text = desc
        p_d.font.size = Pt(13)
        p_d.font.color.rgb = WHITE

    # ==========================================
    # SLIDE 9: Roadmap
    # ==========================================
    slide9 = prs.slides.add_slide(blank_layout)
    apply_background(slide9)
    add_header(slide9, "Future Milestones & Product Scaling", "Product Roadmap")

    rm_box = slide9.shapes.add_textbox(Inches(0.6), Inches(2.0), Inches(12.0), Inches(4.5))
    rm_tf = rm_box.text_frame
    rm_tf.word_wrap = True

    milestones = [
        ("Phase 1: Deep Feature Re-ID (Q3 2026)", "Integrate lightweight, appearance-based person embeddings (such as OSNet or TorchReid) running on edge GPU networks to track customer journeys seamlessly across non-overlapping CCTV camera feeds."),
        ("Phase 2: Multi-Store Enterprise Management (Q4 2026)", "Scale database and Pydantic schemas to support multi-tenant multi-store configurations, aggregating region-wide analytics and performance benchmarks for corporate managers."),
        ("Phase 3: Machine Learning Predictive Scheduling (Q1 2027)", "Train forecasting models on historical checkout arrival patterns. Alert managers to open additional registers 15 minutes BEFORE queue lines build up.")
    ]

    first = True
    for title, desc in milestones:
        p_t = rm_tf.paragraphs[0] if first else rm_tf.add_paragraph()
        first = False
        p_t.text = "🚀  " + title
        p_t.font.size = Pt(16)
        p_t.font.bold = True
        p_t.font.color.rgb = VIOLET_LT
        p_t.space_after = Pt(2)
        if not first:
            p_t.space_before = Pt(12)
            
        p_d = rm_tf.add_paragraph()
        p_d.text = desc
        p_d.font.size = Pt(13)
        p_d.font.color.rgb = WHITE

    # ==========================================
    # SLIDE 10: Summary & CTA
    # ==========================================
    slide10 = prs.slides.add_slide(blank_layout)
    apply_background(slide10)

    title_box = slide10.shapes.add_textbox(Inches(1.0), Inches(1.8), Inches(11.3), Inches(2.5))
    title_tf = title_box.text_frame
    title_tf.word_wrap = True
    
    p_main = title_tf.paragraphs[0]
    p_main.text = "STORE INTELLIGENCE"
    p_main.font.size = Pt(50)
    p_main.font.bold = True
    p_main.font.color.rgb = VIOLET_LT
    p_main.font.name = "Arial"
    
    p_tline = title_tf.add_paragraph()
    p_tline.text = "Bringing digital analytics precision to physical retail storefronts."
    p_tline.font.size = Pt(20)
    p_tline.font.color.rgb = WHITE
    p_tline.font.name = "Arial"
    p_tline.space_before = Pt(8)

    p_summary = title_tf.add_paragraph()
    p_summary.text = "✔ CPU-Optimized & Highly Efficient  |  ✔ Privacy-First & 100% Anonymous  |  ✔ Fully Tested & Verified (83% Cov)"
    p_summary.font.size = Pt(13)
    p_summary.font.bold = True
    p_summary.font.color.rgb = GREEN
    p_summary.font.name = "Arial"
    p_summary.space_before = Pt(20)

    c_box = slide10.shapes.add_textbox(Inches(1.0), Inches(4.8), Inches(11.3), Inches(2.0))
    c_tf = c_box.text_frame
    c_tf.word_wrap = True
    
    p_cta = c_tf.paragraphs[0]
    p_cta.text = "Code is live on GitHub:  https://github.com/Paarth01/Store-Intelligence..."
    p_cta.font.size = Pt(14)
    p_cta.font.bold = True
    p_cta.font.color.rgb = WHITE
    
    p_interactive = c_tf.add_paragraph()
    p_interactive.text = "Try local startup:  double-click run_local.bat  |  Interactive docs:  http://localhost:8000/docs"
    p_interactive.font.size = Pt(13)
    p_interactive.font.color.rgb = MUTED
    p_interactive.space_before = Pt(6)

    p_close = c_tf.add_paragraph()
    p_close.text = "Let's turn offline retail pixels into actionable business growth."
    p_close.font.size = Pt(15)
    p_close.font.italic = True
    p_close.font.color.rgb = VIOLET_LT
    p_close.space_before = Pt(16)

    # Save presentation
    prs.save(output_path)
    print(f"Presentation saved successfully to: {output_path}")

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python generate_ppt.py <output_path>")
        sys.exit(1)
    create_presentation(sys.argv[1])
