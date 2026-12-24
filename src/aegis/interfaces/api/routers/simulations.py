"""Authenticated, local-only simulation persistence."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from aegis.bootstrap.container import VideoIntelligence
from aegis.bootstrap.simulation_lab import Receipt, SaveRequest, save_simulation
from aegis.interfaces.api.dependencies import get_store, require_local_client, require_trusted_caller
from aegis.interfaces.api.errors import ApiError
from aegis.interfaces.api.identity import check_owner
from aegis.interfaces.api.schemas.common import errors

router = APIRouter(
    tags=["Simulation Lab"],
    dependencies=[
        Depends(require_local_client),
        Depends(require_trusted_caller),
    ],
)


@router.post(
    "/simulations/missions",
    response_model=Receipt,
    status_code=201,
    responses={200: {"model": Receipt}, **errors(401, 403, 409, 422, 503)},
)
def save(
    request: Request, body: SaveRequest, response: Response,
    store: Annotated[VideoIntelligence, Depends(get_store)]
) -> Receipt:
    """Explicit import. Same input is safe to retry. Only local simulated missions."""
    check_owner(request, "LAB-" + body.digest[:24])
    try:
        receipt = save_simulation(store, body)
    except ValueError as exc:
        raise ApiError(422, "INVALID_SCENARIO", "Invalid scenario or site timeline.") from exc
    except PermissionError as exc:
        raise ApiError(403, "FORBIDDEN", "Local simulation writes are disabled.") from exc
    response.status_code = 201 if receipt.created else 200
    response.headers["Location"] = f"/api/v1/missions/{receipt.mission}"
    return receipt
