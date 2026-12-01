"""The demo path in a real browser (Chromium via Playwright). See DEMO.md."""
import re

from playwright.sync_api import expect


def test_login_header_and_user_menu(ui):
    ui.login()
    p = ui.page
    expect(p.locator("header")).to_contain_text("Cedar Valley Home Care")
    expect(p.locator("header")).not_to_contain_text("Coding Workflow")
    p.click("header summary")                                     # user badge menu
    expect(p.get_by_text("ds@nestmed.demo")).to_be_visible()
    expect(p.get_by_role("button", name="Reset demo data")).to_be_visible()
    expect(p.get_by_role("button", name="Log out")).to_be_visible()
    # Agency nav: Visits + Dashboard only (no separate "New visit" link)
    expect(p.locator("header nav a")).to_have_text(["Visits", "Dashboard"])


def test_agency_tabs_search_filter(ui):
    ui.login()
    p = ui.page
    expect(p.get_by_role("link", name=re.compile(r"Action needed\s*2"))).to_be_visible()
    expect(p.locator("text=Walter Hensley")).to_be_visible()
    p.get_by_role("link", name=re.compile("All visits")).click()
    expect(p.get_by_text("Showing 1–22 of 22")).to_be_visible()
    p.fill("input[name=q]", "Calloway")
    p.click("button:has-text('Search')")
    expect(p.get_by_text("Showing 1–1 of 1")).to_be_visible()
    p.get_by_role("link", name="Clear").click()
    with p.expect_navigation():
        p.select_option("select[name=status]", label="On hold")
    expect(p.locator("tbody tr")).to_have_count(1)
    expect(p.locator("thead")).not_to_contain_text("Coded by")      # hidden from agency (Q30)


def test_nurse_notes_submit_then_background_processing(ui):
    ui.login()
    p = ui.page
    ui.open_patient("Evelyn Marsh")
    expect(p.locator("#nurse-submit")).to_be_disabled()             # < 20 characters
    p.click("text=Use sample text")
    expect(p.locator("#nurse-submit")).to_be_enabled()
    with p.expect_navigation():
        p.click("#nurse-submit")
    ui.wait_status("Coder review")                                  # page polls and reloads itself
    expect(p.locator("text=Running")).to_be_visible()               # turnaround card: clock started


def test_coder_search_drag_block_make_primary_approve(ui):
    ui.login()
    ui.role("Coder")
    p = ui.page
    ui.open_patient("Harold Brennan")
    rows = p.locator(".code-row")
    expect(rows.first).to_be_visible()
    n = rows.count()
    p.fill("#code-search", "R26.89")
    result = p.locator("#search-results button", has_text="R26.89")
    expect(result).to_contain_text("not allowed as primary")
    result.click()                               # click() fails if the result is clipped / covered
    expect(rows).to_have_count(n + 1)
    # drag the new last row to the top by its handle
    src = rows.last.locator(".drag").bounding_box()
    dst = rows.first.bounding_box()
    p.mouse.move(src["x"] + src["width"] / 2, src["y"] + src["height"] / 2)
    p.mouse.down()
    p.mouse.move(dst["x"] + 20, dst["y"] + 10, steps=20)       # pointer-based drag by the ⠿ handle
    p.mouse.move(dst["x"] + 20, dst["y"] + 4, steps=5)
    p.mouse.up()
    expect(rows.first.locator("input[data-code]")).to_have_value("R26.89")
    expect(p.locator("#findings")).to_contain_text("can't be the primary diagnosis")
    expect(p.locator("#approve-btn")).to_be_disabled()
    p.locator("#findings button", has_text="Make E11.42 primary").click()
    expect(rows.first.locator("input[data-code]")).to_have_value("E11.42")
    expect(p.locator("#approve-btn")).to_be_enabled()
    with p.expect_navigation():
        p.click("#approve-btn")
    expect(p.get_by_text("Approved and sent to QA.")).to_be_visible()
    ui.wait_status("QA review")


def test_coder_hold_builder(ui):
    ui.login()
    ui.role("Coder")
    p = ui.page
    ui.open_patient("Ruth Calloway")
    expect(p.locator("text=Needs physician confirmation")).to_be_visible()
    p.click("button:has-text('Ask physician to confirm')")         # pre-fills a hold item
    builder = p.locator("#hold-builder")
    expect(builder).to_be_visible()
    expect(builder.locator("select").first).to_have_value("PHYSICIAN_CONFIRMATION")
    expect(p.locator("#hold-send")).to_be_enabled()
    builder.get_by_text("+ Add item").click()
    expect(p.locator("#hold-send")).to_be_disabled()               # new item has no reason / note yet
    builder.locator("select").nth(1).select_option("NURSE_DOC_INCOMPLETE")
    expect(p.locator("#hold-send")).to_be_disabled()               # still no note
    builder.locator("textarea").nth(1).fill("Please send the wound measurements.")
    expect(p.locator("#hold-send")).to_be_enabled()
    with p.expect_navigation():
        p.click("#hold-send")
    expect(p.get_by_text("Hold sent to the agency")).to_be_visible()
    ui.wait_status("On hold")


def test_agency_answers_hold_with_pdf_upload(ui, tmp_path):
    ui.login()
    p = ui.page
    ui.open_patient("Walter Hensley")
    expect(p.locator("#resolve-submit")).to_be_disabled()
    pdf = tmp_path / "signed-f2f.pdf"
    pdf.write_bytes(p.request.get(ui.base + "/samples/signed-f2f.pdf").body())
    p.set_input_files("#resolve-form input[name=files]", str(pdf))
    expect(p.locator("#resolve-submit")).to_be_enabled()
    with p.expect_navigation():
        p.click("#resolve-submit")
    ui.wait_status("Coder review")
    expect(p.locator("text=Hold response: signed-f2f.pdf")).to_be_visible()


def test_qa_edit_score_submit_ready_to_bill(ui):
    ui.login()
    ui.role("Coder")
    p = ui.page
    ui.open_patient("Harold Brennan")
    with p.expect_navigation():
        p.click("#approve-btn")
    ui.role("QA")
    ui.open_patient("Harold Brennan")
    expect(p.locator("#qa-score")).to_contain_text("100")
    p.locator(".code-row").last.locator("[data-remove]").click()  # remove a secondary
    expect(p.locator("#qa-score")).to_contain_text("98")
    p.fill("textarea[name=feedback]", "Removed an unsupported code (e2e).")
    with p.expect_navigation():
        p.click("#approve-btn")                                     # "Submit QA → write to EMR"
    ui.wait_status("Ready to bill")
    expect(p.get_by_text("Step 10 · Green light")).to_be_visible()
    expect(p.get_by_text("QA score 98", exact=True)).to_be_visible()


def test_document_expand_viewer(ui):
    ui.login()
    p = ui.page
    ui.open_patient("Harold Brennan")
    p.click("button:has-text('Expand')")
    viewer = p.locator("#docview")
    expect(viewer).to_be_visible()
    expect(p.locator("#docview-title")).to_have_text("Physician order & F2F")
    p.keyboard.press("Escape")
    expect(viewer).to_be_hidden()


def test_manager_all_agencies_paginated_and_read_only(ui):
    ui.login()
    ui.role("Manager")
    p = ui.page
    expect(p.get_by_text("Showing 1–25 of 110")).to_be_visible()
    p.get_by_role("link", name="Next ›").click()
    expect(p.get_by_text("Showing 26–50 of 110")).to_be_visible()
    expect(p.locator("text=Weekly QA accuracy")).to_be_visible()
    with p.expect_navigation():
        p.locator("tr[onclick*='/visits/']").first.click()       # a chart row (not the trend / agency tables)
    expect(p.locator("text=read-only")).to_be_visible()
    expect(p.locator("#approve-btn")).to_have_count(0)
    expect(p.locator("#code-search")).to_have_count(0)


def test_viewer_closes_with_x_and_click_outside_and_has_new_tab_link(ui):
    ui.login()
    p = ui.page
    ui.open_patient("Harold Brennan")
    viewer = p.locator("#docview")
    p.click("button:has-text('Expand')")
    expect(p.locator("#docview-tab")).to_have_attribute("href", re.compile(r"^/documents/\d+$"))
    p.click("#docview button[aria-label='Close']")
    expect(viewer).to_be_hidden()
    p.click("button:has-text('Expand')")
    expect(viewer).to_be_visible()
    p.mouse.click(5, 5)                                         # backdrop, outside the dialog
    expect(viewer).to_be_hidden()


def test_reset_confirmation_cancel_keeps_data(ui):
    ui.login()
    p = ui.page
    ui.open_patient("Evelyn Marsh")
    p.click("text=Use sample text")
    p.click("button:has-text('Save draft')")
    ui.accept_dialogs = False                                   # press "Cancel" on the reset prompt
    p.click("header summary")
    p.get_by_role("button", name="Reset demo data").click()
    ui.open_patient("Evelyn Marsh")
    expect(p.locator("#notes")).not_to_have_value("")           # draft still there: nothing was reset


def test_layout_works_at_1280px_without_horizontal_scroll(ui):
    p = ui.page
    p.set_viewport_size({"width": 1280, "height": 900})
    ui.login()
    for path in ["/agency?tab=all", "/dashboard"]:
        ui.go(path)
        assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), path
    ui.open_patient("Harold Brennan")
    assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    ui.role("Coder")
    ui.open_patient("Harold Brennan")
    assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    ui.role("Manager")
    assert p.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_hold_response_that_does_not_fix_it_goes_back_on_hold(ui):
    ui.login()
    p = ui.page
    ui.open_patient("Walter Hensley")
    p.fill("#resolve-form input[name=note]", "Doctor will sign next week")
    with p.expect_navigation():
        p.click("#resolve-submit")
    ui.wait_status("On hold")                                   # re-checked, still unsigned → new automatic hold
    expect(p.get_by_text("5. Hold ×2")).to_be_visible()
    expect(p.locator("text=waiting on you")).to_be_visible()
    expect(p.get_by_text("Paused · waiting on agency")).to_be_visible()   # turnaround card status line


def test_emr_failure_then_retry_in_browser(ui):
    ui.login()
    ui.role("Coder")
    p = ui.page
    ui.open_patient("Harold Brennan")
    with p.expect_navigation():
        p.click("#approve-btn")
    ui.role("QA")
    ui.open_patient("Harold Brennan")
    with p.expect_navigation():
        p.click("text=turn on")                                 # demo switch: simulate EMR failure
    with p.expect_navigation():
        p.click("#approve-btn")
    ui.wait_status("EMR write failed")
    expect(p.locator("span.text-rose-700", has_text="EMR rejected the update")).to_be_visible()   # EMR panel error
    with p.expect_navigation():
        p.click("text=turn off")
    with p.expect_navigation():
        p.click("button:has-text('Retry EMR write')")
    ui.wait_status("Ready to bill")


def test_stale_page_in_second_tab_is_refused(ui):
    ui.login()
    ui.role("Coder")
    p = ui.page
    ui.open_patient("Harold Brennan")
    url = p.url
    tab2 = p.context.new_page()
    tab2.goto(url)
    tab2.locator(".code-row").first.wait_for()
    with p.expect_navigation():
        p.click("#approve-btn")                                 # tab 1 approves → chart moves to QA
    with tab2.expect_navigation():
        tab2.click("button[value=save]")                        # tab 2 still shows the old version
    expect(tab2.get_by_text("This chart changed since you opened it")).to_be_visible()
