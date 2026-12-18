import base64
import uuid

CAR = {"brand": "Toyota", "plate": "A123BC777", "owner": "Иванов", "year": 2018}
PASSWORD = "secret123"


def basic(username: str, password: str = PASSWORD) -> dict:
    token = base64.b64encode(f"{username}:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def register(client) -> str:
    username = "user_" + uuid.uuid4().hex[:8]
    response = client.post("/auth/register", json={"username": username, "password": PASSWORD})
    assert response.status_code == 201
    return username


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_create_car(client):
    """Создание: 201, автор ставится сервером, запись читается обратно."""
    username = register(client)
    response = client.post("/api/cars", json=CAR, headers=basic(username))
    assert response.status_code == 201
    car = response.json()
    assert car["id"] and car["brand"] == "Toyota" and car["owner_id"]
    assert client.get(f"/api/cars/{car['id']}").status_code == 200


def test_unknown_car_returns_404(client):
    """Несуществующий id: 404."""
    response = client.get("/api/cars/999999")
    assert response.status_code == 404
    assert "error" in response.json()


def test_create_without_auth_returns_401(client):
    """Изменять без входа нельзя: 401."""
    response = client.post("/api/cars", json=CAR)
    assert response.status_code == 401


def test_wrong_password_returns_401(client):
    username = register(client)
    response = client.get("/auth/me", headers=basic(username, "wrong-password"))
    assert response.status_code == 401


def test_other_users_car_returns_403(client):
    owner, stranger = register(client), register(client)
    car = client.post("/api/cars", json=CAR, headers=basic(owner)).json()
    response = client.delete(f"/api/cars/{car['id']}", headers=basic(stranger))
    assert response.status_code == 403


def test_repair_status_must_follow_order(client):
    """Правило темы: нельзя пропустить статус, иначе 409."""
    username = register(client)
    auth = basic(username)
    car = client.post("/api/cars", json=CAR, headers=auth).json()
    repair = client.post(
        f"/api/cars/{car['id']}/repairs", json={"description": "Замена масла", "cost": 3500}, headers=auth
    )
    assert repair.status_code == 201
    skip = client.patch(
        f"/api/cars/{car['id']}/repairs/{repair.json()['id']}/status", json={"status": "done"}, headers=auth
    )
    assert skip.status_code == 409


def test_validation_error_returns_400(client):
    username = register(client)
    response = client.post("/api/cars", json={**CAR, "brand": ""}, headers=basic(username))
    assert response.status_code == 400
    assert response.json()["field"] == "brand"
