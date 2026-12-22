"""Тесты нового портала: страницы и статика."""


async def test_portal_page_served(client):
    response = await client.get("/portal")
    assert response.status_code == 200
    html = response.text
    assert "/static/css/app.css" in html
    assert "/static/js/portal.js" in html
    assert 'id="view"' in html
    assert 'id="task-dialog"' in html
    assert 'id="stimul-dialog"' in html
    assert 'id="advice-dialog"' in html
    assert 'data-tab="overview"' in html
    assert 'data-tab="tasks"' in html
    assert 'data-tab="kanban"' in html
    assert 'data-tab="finance"' in html
    assert 'data-tab="settings"' in html
    # По умолчанию — дневная тема.
    assert 'stored === "dark" ? "dark" : "light"' in html


async def test_kanban_form_avoids_name_id_collision(client):
    """Скрытое поле не должно называться id.

    Иначе браузер возвращает его в `form.id` вместо строки с id формы,
    и общий submit-обработчик не находит форму канбана.
    """
    html = (await client.get("/portal")).text
    assert 'id="kanban-form"' in html
    assert 'name="card_id"' in html
    start = html.index('id="kanban-form"')
    end = html.index("</form>", start)
    assert 'name="id"' not in html[start:end]

    js = (await client.get("/static/js/portal.js")).text
    assert 'getAttribute("id")' in js
    assert "form.card_id.value" in js


async def test_legacy_portal_tasks_page_served(client):
    response = await client.get("/portal/tasks")
    assert response.status_code == 200
    assert "/static/js/portal.js" in response.text


async def test_static_assets_served(client):
    css = await client.get("/static/css/app.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]
    assert "--accent" in css.text

    js = await client.get("/static/js/portal.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]
    assert "/tasks?limit=200" in js.text
    assert "/tasks/advice" in js.text
    assert "Дать совет" in js.text
    assert "kv-wide" in js.text

    auth_js = await client.get("/static/js/auth.js")
    assert auth_js.status_code == 200


async def test_login_and_register_pages_have_new_design(client):
    login = await client.get("/login")
    assert login.status_code == 200
    assert 'id="login-form"' in login.text
    assert "/auth/login" in login.text
    assert "/static/js/auth.js" in login.text
    assert "auth-brand" in login.text

    register = await client.get("/register")
    assert register.status_code == 200
    assert 'id="register-form"' in register.text
    assert "/auth/register" in register.text
    assert "password_confirm" in register.text


async def test_portal_enter_has_loading_and_error_states(client):
    response = await client.get("/portal/enter?token=abc")
    assert response.status_code == 200
    html = response.text
    assert "/auth/portal-link" in html
    assert 'id="enter-loading"' in html
    assert 'id="enter-error"' in html
    # Вход по ссылке из чата открывает вкладку «Задачи».
    assert '"/portal#tasks"' in html
