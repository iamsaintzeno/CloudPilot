import os

import httpx
from fastapi import FastAPI, Response

app = FastAPI()
CLIENT = httpx.Client(trust_env=False)

DEPENDENCY_URL = os.getenv(
    "DEPENDENCY_URL",
    "http://127.0.0.1:8002/health",
)


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    try:
        dependency_response = CLIENT.get(DEPENDENCY_URL, timeout=1.0)
        is_healthy = dependency_response.status_code == 200
    except httpx.RequestError:
        is_healthy = False

    if is_healthy:
        return {"status": "healthy"}

    response.status_code = 503
    return {"status": "unhealthy"}

