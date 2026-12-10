"""Composition for code-related API routes."""

import inspect
from typing import Any

from fastapi import APIRouter
from fastapi.datastructures import DefaultPlaceholder

from ..code_format_service import CodeFormatService
from ..project_files import ProjectFileService
from ..workspace_diff_service import WorkspaceDiffService
from .diff import register_diff_routes
from .files import register_file_routes
from .format import register_format_routes
from .execution import register_execution_routes
from ..workspace_execution import WorkspaceExecutionService

_ROUTER_SUPPORTS_STRICT_CONTENT_TYPE = (
    "strict_content_type" in inspect.signature(APIRouter.__init__).parameters
)


def register_code_routes(
    parent: APIRouter,
    files: ProjectFileService,
    diffs: WorkspaceDiffService,
    formatter: CodeFormatService,
    execution: WorkspaceExecutionService,
) -> None:
    fast_extend = (
        not parent.prefix
        and not parent.tags
        and not parent.responses
        and not parent.callbacks
        and parent.deprecated is None
        and parent.include_in_schema
        and isinstance(parent.default_response_class, DefaultPlaceholder)
        and isinstance(parent.generate_unique_id_function, DefaultPlaceholder)
    )
    router_kwargs: dict[str, Any] = {
        "prefix": "/api/code",
        "tags": ["code"],
        "dependencies": list(parent.dependencies) if fast_extend else None,
    }
    if fast_extend:
        router_kwargs["route_class"] = parent.route_class
    if _ROUTER_SUPPORTS_STRICT_CONTENT_TYPE and hasattr(parent, "strict_content_type"):
        router_kwargs["strict_content_type"] = parent.strict_content_type
    router = APIRouter(**router_kwargs)
    register_file_routes(router, files)
    register_format_routes(router, formatter)
    register_diff_routes(router, diffs)
    register_execution_routes(router, execution)
    if fast_extend:
        parent.routes.extend(router.routes)
    else:
        parent.include_router(router)


__all__ = ["register_code_routes"]
