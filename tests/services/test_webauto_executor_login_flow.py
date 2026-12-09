"""Login-flow detection: those scripts must run without injected login state."""

from __future__ import annotations

from deeptutor.services.webauto.executor import _is_login_flow


def test_detects_ts_login_flow_via_credentials():
    content = """
    const USERNAME = process.env.E2E_USERNAME;
    await page.getByTestId('username').fill(USERNAME);
    """
    assert _is_login_flow(content)


def test_detects_negative_login_flow_via_invalid_credentials():
    content = """
    const INVALID_PASSWORD = process.env.E2E_INVALID_PASSWORD ?? 'invalid_password';
    await page.getByTestId('password').fill(INVALID_PASSWORD);
    """
    assert _is_login_flow(content)


def test_detects_python_login_flow_via_password_locator():
    content = """
    page.get_by_label("Password").fill(os.environ.get("E2E_PASSWORD", ""))
    """
    assert _is_login_flow(content)


def test_ignores_non_login_flows():
    content = """
    await page.goto('inventory');
    await expect(page.getByTestId('item-0-title-link')).toBeVisible();
    """
    assert not _is_login_flow(content)
