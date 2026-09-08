import frontend


def test_home_page_loads():
    client = frontend.app.test_client()
    response = client.get("/")
    assert response.status_code == 200
    assert b"Cloud360" in response.data
    assert b"Approve configuration & create PR" not in response.data
    assert b"What will happen" in response.data
    assert b"user-facing resource" in response.data
