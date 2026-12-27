import pytest
from sqlalchemy import select

from app.errors import DomainError
from app.models import AuthToken, User
from app.seed import TEST_LOGINS, TEST_PASSWORD, seed_test_logins
from app.services.profile import normalise_allergens

SIGNUP = {
    "email": "Asha@example.com",
    "password": "correct horse",
    "name": "Asha",
    "city": "bangalore",
    "address": "12 MG Road",
    "diet": "veg",
    "allergens": ["Peanuts"],
    "default_budget": 400,
}


async def test_signup_login_logout(make_client):
    a = make_client()
    res = await a.post("/api/auth/signup", json=SIGNUP)
    assert res.status_code == 201
    assert "httponly" in res.headers["set-cookie"].lower()
    me = (await a.get("/api/me")).json()
    assert (me["city"], me["allergens"], me["diet"]) == ("Bengaluru", ["peanut"], "veg")

    b = make_client()
    assert (await b.post("/api/auth/signup", json=SIGNUP)).status_code == 409
    creds = {"email": "asha@example.com", "password": "correct horse"}
    assert (await b.post("/api/auth/login", json=creds | {"password": "nope"})).status_code == 401
    assert (await b.post("/api/auth/login", json=creds)).status_code == 200

    old_cookie = dict(b.cookies)
    await b.post("/api/auth/logout")
    b.cookies.update(old_cookie)
    assert (await b.get("/api/me")).status_code == 401  # revoked, not just forgotten
    assert (await a.get("/api/me")).status_code == 200  # other sessions survive


async def test_secrets_are_hashed(make_client, session):
    c = make_client()
    await c.post("/api/auth/signup", json=SIGNUP | {"email": "hash@example.com"})
    token = (await c.post("/api/tokens")).json()["token"]
    user = await session.scalar(select(User).where(User.email == "hash@example.com"))
    assert user.password_hash.startswith("$argon2")
    assert token not in set(await session.scalars(select(AuthToken.token_hash)))


async def test_password_is_not_echoed_in_validation_errors(make_client):
    res = await make_client().post("/api/auth/signup", json=SIGNUP | {"password": "hunter2"})
    assert res.status_code == 422
    assert "hunter2" not in res.text


async def test_unknown_allergen_is_a_clear_422(make_client):
    res = await make_client().post("/api/eval/token", json={"diet": "veg", "allergens": ["kiwi"]})
    assert res.status_code == 422
    assert res.json()["error"]["code"] == "UNKNOWN_ALLERGEN"


async def test_missing_or_wrong_token_is_401(make_client):
    assert (await make_client().get("/api/me")).status_code == 401
    assert (await make_client("twg_fake").get("/api/me")).status_code == 401


async def test_eval_token_contract(eval_user):
    a = await eval_user(diet="jain", allergens=["peanut", "dairy"], city="Pune", budget=500)
    b = await eval_user(diet="jain", allergens=["peanut", "dairy"], city="Pune", budget=500)
    pa, pb = (await a.get("/api/me")).json(), (await b.get("/api/me")).json()
    assert pa["id"] != pb["id"]  # a fresh user every time
    assert (pa["diet"], pa["allergens"], pa["city"], pa["default_budget"]) == (
        "jain", ["dairy", "peanut"], "Pune", 500,
    )  # fmt: skip


@pytest.mark.parametrize("diet", ["veg", "jain", "eggetarian", "nonveg"])
async def test_eval_token_accepts_every_contract_diet(eval_user, diet):
    assert (await (await eval_user(diet=diet)).get("/api/me")).json()["diet"] == diet


async def test_profile_patch_changes_only_what_is_sent(eval_user):
    c = await eval_user(diet="veg", allergens=["soy"], budget=300)
    after = (await c.patch("/api/me", json={"city": "Mumbai"})).json()
    assert (after["city"], after["diet"], after["allergens"]) == ("Mumbai", "veg", ["soy"])
    assert after["default_budget"] == 300
    after = (await c.patch("/api/me", json={"default_budget": None, "diet": None})).json()
    assert after["default_budget"] is None and after["diet"] == "veg"


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        (["Peanuts"], ["peanut"]),
        (["nuts"], ["peanut", "tree_nut"]),
        (["tree nuts"], ["tree_nut"]),
        (["Tree-Nut"], ["tree_nut"]),
        (["milk", "eggs"], ["dairy", "egg"]),
        (["seafood"], ["fish", "shellfish"]),
        (["shellfish allergy"], ["shellfish"]),
        (["none", ""], []),
    ],
)
def test_allergen_words(typed, expected):
    assert normalise_allergens(typed) == expected


def test_allergen_we_cannot_check_is_refused():
    with pytest.raises(DomainError) as err:
        normalise_allergens(["sesame"])
    assert err.value.code == "UNKNOWN_ALLERGEN"


async def test_demo_accounts_are_separate(make_client):
    a, b = make_client(), make_client()
    ids = {(await c.post("/api/auth/demo")).json()["id"] for c in (a, b)}
    assert len(ids) == 2 and (await a.get("/api/me")).json()["diet"] == "veg"


async def test_password_guessing_is_slowed_down(make_client):
    c = make_client()
    signup = SIGNUP | {"email": "guess@example.com"}
    await c.post("/api/auth/signup", json=signup)
    body = {"email": "guess@example.com", "password": "wrong"}
    codes = [(await c.post("/api/auth/login", json=body)).status_code for _ in range(9)]
    assert codes == [401] * 8 + [429]
    right = body | {"password": signup["password"]}
    assert (await c.post("/api/auth/login", json=right)).status_code == 429
    other = {"email": "someone@example.com", "password": "wrong"}
    assert (await c.post("/api/auth/login", json=other)).status_code == 401


async def test_the_published_test_logins_work_and_are_made_once(make_client, session):
    await seed_test_logins(session)  # the app also does this at start
    for login in TEST_LOGINS:
        c = make_client()
        body = {"email": login["email"], "password": TEST_PASSWORD}
        assert (await c.post("/api/auth/login", json=body)).json()["diet"] == login["diet"]
