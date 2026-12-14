from __future__ import annotations

import os
import re
from pathlib import Path
import shutil
from typing import Any, Literal, Mapping

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from sec_agent.runtime_bridge.paths import RuntimePathRegistry, resolve_runtime_paths
from sec_agent.agent_runtime.runtime_foundation import (
    RuntimeFoundation,
    RuntimeFoundationError,
)
from sec_agent.workbench.api_contracts import install_api_contracts
from sec_agent.workbench.store import WorkbenchStore, default_store_path

from .api.operations import build_operations_router
from .api.source_intake import build_source_intake_router
from .api.v1.research_evidence_packs import build_research_evidence_pack_router
from .api.v1.research_retrieval import build_research_retrieval_router
from .api.v1.research_workspace import build_research_workspace_router
from .application.research_evidence_pack_service import ResearchEvidencePackService
from .application.research_retrieval_service import ResearchRetrievalService
from .application.research_workspace_service import ResearchWorkspaceService
from .application.source_intake_service import SourceIntakeService


APP_ROOT = Path(__file__).resolve().parents[1]
FRONTEND_ROOT = APP_ROOT / "frontend"
FRONTEND_DIST_ROOT = FRONTEND_ROOT / "dist"
CODE_ROOT = Path(
    os.environ.get(
        "FINSIGHT_WORKBENCH_REPO_ROOT",
        Path(__file__).resolve().parents[3],
    )
).resolve()


class BuildAssets(StaticFiles):
    """Only versioned public bundles can be reused without contacting the server."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if (response.status_code in (200, 304)
                and re.fullmatch(r"[A-Za-z0-9_.-]+-[A-Za-z0-9_-]{8}\.(?:js|css)", path)
                and not any(key.lower() == b"range" for key, _ in scope["headers"])):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


def create_app(
    store_path: str | Path | None = None,
    current_research_evidence_pack_service: ResearchEvidencePackService | None = None,
    research_workspace_service: ResearchWorkspaceService | None = None,
    research_retrieval_service: ResearchRetrievalService | None = None,
    source_intake_service: SourceIntakeService | None = None,
    workbench_runtime_mode: Literal["current", "fixture"] = "current",
    frontend_dist_root: str | Path | None = None,
    **retired_product_services: object,
) -> FastAPI:
    """Compose the only active FIN 0.1.3 product and operator surfaces.

    Retired Point02/03, FIN 0.1.2 and r53-r60 services are deliberately not
    imported.  A stale caller may still reach this signature, but a non-null
    retired injection fails explicitly instead of silently rebuilding the old
    product graph.
    """

    if os.environ.get("FINSIGHT_REPORT_SESSION_API_URL"):
        return create_report_session_app(frontend_dist_root=frontend_dist_root)

    if os.environ.get("FINSIGHT_AUTH_MODE", "local") != "local":
        raise ValueError("oidc_pilot_requires_private_native_session_api")

    if workbench_runtime_mode not in {"current", "fixture"}:
        raise ValueError("workbench_runtime_mode_invalid")
    supplied_retired = sorted(
        key for key, value in retired_product_services.items() if value is not None
    )
    if supplied_retired:
        raise ValueError(
            "retired_product_service_injection_forbidden:"
            + ",".join(supplied_retired)
        )

    if (workbench_runtime_mode == "current"
            and current_research_evidence_pack_service is None
            and research_workspace_service is None
            and research_retrieval_service is None
            and not os.environ.get("FINSIGHT_RESEARCH_RESOURCES_ROOT")):
        return create_unconfigured_app(frontend_dist_root=frontend_dist_root)

    runtime_paths = resolve_runtime_paths(CODE_ROOT)
    resolved_frontend_dist_root = Path(
        frontend_dist_root or FRONTEND_DIST_ROOT
    ).resolve()
    store = WorkbenchStore(
        store_path
        or default_store_path(
            CODE_ROOT,
            workbench_private_root=runtime_paths.workbench_private_root,
        )
    )
    evidence_packs = (
        current_research_evidence_pack_service
        or ResearchEvidencePackService.from_runtime_paths(CODE_ROOT, runtime_paths)
    )
    workspace = research_workspace_service
    if workspace is None and current_research_evidence_pack_service is None:
        workspace = ResearchWorkspaceService.from_runtime_paths(
            CODE_ROOT, evidence_packs
        )
    retrieval = research_retrieval_service
    if retrieval is None and current_research_evidence_pack_service is None:
        retrieval = ResearchRetrievalService.from_runtime_paths(
            CODE_ROOT,
            runtime_paths=runtime_paths,
        )
    source_intake = source_intake_service or SourceIntakeService.from_runtime_paths(
        CODE_ROOT,
        runtime_paths,
    )
    runtime_state_root = Path(
        os.environ.get(
            "FINSIGHT_AGENT_RUNTIME_STATE_ROOT",
            CODE_ROOT / ".codex_runtime",
        )
    ).resolve()
    runtime_foundation = RuntimeFoundation.from_environment(
        os.environ,
        default_state_root=runtime_state_root,
    )
    if runtime_foundation.profile == "postgres_pilot":
        raise RuntimeFoundationError("postgres_pilot_runtime_not_composed")

    app = FastAPI(
        title="FinSight Research Workbench API",
        version="0.1.3",
        description=(
            "Identity-bound reviewed research workspace and isolated operator API."
        ),
    )
    app.state.workbench_runtime_mode = workbench_runtime_mode
    app.state.runtime_paths = runtime_paths
    app.state.primary_product_route = "/workspace"
    app.state.operator_route = "/operations"
    app.state.retired_product_runtime_loaded = False
    app.state.runtime_foundation = (
        runtime_foundation.public_projection()
    )
    install_api_contracts(app)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
        allow_headers=["*"],
    )

    app.include_router(
        build_research_evidence_pack_router(evidence_packs), prefix="/api/v1"
    )
    if workspace is not None:
        app.include_router(
            build_research_workspace_router(workspace), prefix="/api/v1"
        )
    if retrieval is not None:
        app.include_router(
            build_research_retrieval_router(retrieval), prefix="/api/v1"
        )
    def system_status() -> dict[str, Any]:
        return _system_status(
            store=store,
            runtime_paths=runtime_paths,
            evidence_packs=evidence_packs,
            fixture_mode=workbench_runtime_mode == "fixture",
            frontend_dist_root=resolved_frontend_dist_root,
            runtime_foundation=(
                runtime_foundation.public_projection()
            ),
        )

    app.include_router(
        build_operations_router(
            store=store,
            repository_root=CODE_ROOT,
            system_status=system_status,
        ),
        prefix="/api",
    )
    app.include_router(
        build_source_intake_router(source_intake),
        prefix="/api",
    )

    if (resolved_frontend_dist_root / "assets").exists():
        app.mount(
            "/assets",
            BuildAssets(directory=resolved_frontend_dist_root / "assets"),
            name="assets",
        )

    from .oidc_login import install_identity_status
    install_identity_status(app)
    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {
            "status": "ok",
            "service": "finsight-workbench",
            "version": "0.1.3",
            "primary_product_route": "/workspace",
            "operator_route": "/operations",
        }

    @app.get("/api/readiness")
    def readiness() -> JSONResponse:
        result = _evidence_pack_readiness(
            evidence_packs,
            fixture_mode=workbench_runtime_mode == "fixture",
        )
        return JSONResponse(
            status_code=200 if result["all_ready"] else 503,
            content={
                **result,
                "service": "finsight-workbench",
                "required_data_env": "FINSIGHT_DATA_ROOT",
            },
        )

    @app.get("/api/system/status", include_in_schema=False)
    def retired_system_status_alias() -> RedirectResponse:
        return RedirectResponse("/api/operations/status", status_code=307)

    @app.get("/", include_in_schema=False)
    def root_redirect() -> RedirectResponse:
        return RedirectResponse("/workspace", status_code=307)

    @app.get("/workspace", response_class=HTMLResponse, include_in_schema=False)
    @app.get(
        "/workspace/{frontend_path:path}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    def workspace_entrypoint(frontend_path: str = "") -> str:
        return _frontend_index(resolved_frontend_dist_root)

    @app.get("/operations", response_class=HTMLResponse, include_in_schema=False)
    @app.get(
        "/operations/{frontend_path:path}",
        response_class=HTMLResponse,
        include_in_schema=False,
    )
    def operations_entrypoint(frontend_path: str = "") -> str:
        return _frontend_index(resolved_frontend_dist_root)

    @app.get("/legacy", include_in_schema=False)
    @app.get("/legacy/{frontend_path:path}", include_in_schema=False)
    def legacy_frontend_redirect(frontend_path: str = "") -> RedirectResponse:
        return RedirectResponse("/operations", status_code=308)

    @app.get("/current", include_in_schema=False)
    @app.get("/current/{frontend_path:path}", include_in_schema=False)
    @app.get("/next", include_in_schema=False)
    @app.get("/next/{frontend_path:path}", include_in_schema=False)
    @app.get("/tasks", include_in_schema=False)
    @app.get("/cases", include_in_schema=False)
    @app.get("/cases/{frontend_path:path}", include_in_schema=False)
    def retired_product_frontend_redirect(
        frontend_path: str = "",
    ) -> RedirectResponse:
        return RedirectResponse("/workspace", status_code=308)

    @app.api_route(
        "/api/r53-r60/{retired_path:path}",
        methods=["GET", "POST", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    def retired_r53_api(retired_path: str) -> JSONResponse:
        return _retired_api_response(
            family="r53_r60_product_surface",
            replacement="/api/v1/research-cases",
        )

    @app.api_route(
        "/api/v1/current-product/{retired_path:path}",
        methods=["GET", "POST", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    def retired_current_product_api(retired_path: str) -> JSONResponse:
        return _retired_api_response(
            family="fin_0_1_2_current_product",
            replacement="/api/v1/research-cases",
        )

    @app.api_route(
        "/api/v1/cases/{retired_path:path}",
        methods=["GET", "POST", "PATCH", "DELETE"],
        include_in_schema=False,
    )
    def retired_fixture_case_api(retired_path: str) -> JSONResponse:
        return _retired_api_response(
            family="point02_fixture_case",
            replacement="/api/v1/research-cases",
        )

    return app


def create_unconfigured_app(frontend_dist_root=None):
    """Start the public shell without loading a developer's saved case history."""
    app = FastAPI(title="FinSight Research Workbench", version="0.1.3")
    from .oidc_login import install_identity_status
    install_identity_status(app)
    dist = Path(frontend_dist_root or FRONTEND_DIST_ROOT)
    if (dist / "assets").is_dir():
        app.mount("/assets", BuildAssets(directory=dist / "assets"), name="assets")

    @app.get("/api/health")
    def health():
        return {"status": "ok", "service": "finsight-workbench", "version": "0.1.3",
                "mode": "unconfigured", "primary_product_route": "/workspace"}

    @app.get("/api/readiness")
    def readiness():
        return JSONResponse(status_code=503, content={"status": "data_mount_required",
            "all_ready": False, "items": [], "detail": "Connect a research service and your own data to run research."})

    @app.get("/api/v1/research-cases")
    def cases():
        return {"items": [], "evidence_objects_ready": False}

    @app.get("/api/v1/current-research/evidence-packs/{case_key}")
    def unavailable_case(case_key: str):
        raise HTTPException(status_code=503, detail="research_data_not_configured")

    @app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                   include_in_schema=False)
    def research_service_required(path: str):
        return JSONResponse(status_code=503, content={
            "detail": "尚未配置研究服务。请按快速开始文档连接运行服务和研究资料后，再启动研究。",
            "code": "research_service_not_configured",
        })

    @app.get("/", include_in_schema=False)
    def root_redirect():
        return RedirectResponse("/workspace")

    @app.get("/workspace", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/workspace/{path:path}", response_class=HTMLResponse, include_in_schema=False)
    def workspace(path: str = ""):
        return _frontend_index(dist)

    return app


def _frontend_index(frontend_dist_root: Path) -> str:
    path = frontend_dist_root / "index.html"
    if path.is_file():
        return path.read_text(encoding="utf-8")
    raise HTTPException(status_code=503, detail="frontend_not_built")


def _system_status(
    *,
    store: WorkbenchStore,
    runtime_paths: RuntimePathRegistry,
    evidence_packs: ResearchEvidencePackService,
    fixture_mode: bool,
    frontend_dist_root: Path,
    runtime_foundation: Mapping[str, object],
) -> dict[str, Any]:
    store_health = store.inspect_health()
    product_readiness = _evidence_pack_readiness(
        evidence_packs,
        fixture_mode=fixture_mode,
    )
    paths = {
        "code_root": _path_status(CODE_ROOT),
        "primary_data_root": _path_status(runtime_paths.primary_data_root),
        "reviewed_evidence": _path_status(runtime_paths.reviewed_evidence_root),
        "workbench_state": _path_status(runtime_paths.workbench_private_root),
        "object_store": _path_status(runtime_paths.object_store_root),
        "company_financial_fact_mart": _path_status(
            runtime_paths.company_financial_fact_mart_path
        ),
        "frontend_dist": _path_status(frontend_dist_root),
    }
    checks = {
        "store": store_health.status,
        "frontend": (
            "available" if (frontend_dist_root / "index.html").is_file() else "missing"
        ),
        "code_root": "ok" if paths["code_root"]["exists"] else "missing",
        "workbench_state": (
            "ok" if paths["workbench_state"]["writable"] else "not_writable"
        ),
        "reviewed_evidence_objects": (
            "ready" if product_readiness["all_ready"] else "data_mount_required"
        ),
    }
    critical_ok = (
        store_health.status == "ok"
        and checks["code_root"] == "ok"
        and checks["workbench_state"] == "ok"
    )
    return {
        "status": "ok" if critical_ok else "degraded",
        "service": "finsight-workbench",
        "version": "0.1.3",
        "checks": checks,
        "store": store_health,
        "paths": paths,
        "product_runtime": {
            "primary_route": "/workspace",
            "operator_route": "/operations",
            "retired_product_runtime_loaded": False,
            "readiness": product_readiness,
            "dell_reference_vertical": dict(runtime_foundation),
        },
    }


def _evidence_pack_readiness(
    evidence_packs: object,
    *,
    fixture_mode: bool,
) -> dict[str, Any]:
    readiness = getattr(evidence_packs, "readiness", None)
    if callable(readiness):
        return dict(readiness())
    return {
        "status": "fixture_injected" if fixture_mode else "readiness_contract_missing",
        "all_ready": fixture_mode,
        "unavailable_case_keys": [],
        "cases": [],
    }


def _path_status(path: Path) -> dict[str, object]:
    target = path if path.exists() else path.parent
    if not target.exists():
        target = CODE_ROOT
    try:
        usage = shutil.disk_usage(target)
        total_bytes = int(usage.total)
        free_bytes = int(usage.free)
    except OSError:
        total_bytes = 0
        free_bytes = 0
    return {
        "path": str(path),
        "exists": path.exists(),
        "is_dir": path.is_dir(),
        "writable": os.access(target, os.W_OK),
        "total_bytes": total_bytes,
        "free_bytes": free_bytes,
    }


def _retired_api_response(*, family: str, replacement: str) -> JSONResponse:
    return JSONResponse(
        status_code=410,
        content={
            "reason": "retired_product_api",
            "family": family,
            "replacement": replacement,
            "product_version": "FIN 0.1.3",
        },
    )


def create_report_session_app(frontend_dist_root=None):
    """Local review deployment of the existing Workbench, not a second runner."""
    import json
    from contextlib import asynccontextmanager
    from fastapi.middleware.trustedhost import TrustedHostMiddleware
    from .api.v1.report_sessions import ReportSessionService, build_report_sessions_router
    from sec_agent.agent_runtime.report_session import load_session_materials
    settings_path = os.environ.get("FINSIGHT_REPORT_SESSION_SETTINGS")
    settings = json.loads(Path(settings_path).read_text(encoding="utf-8")) if settings_path else {}
    state_root = Path(os.environ.get("FINSIGHT_LOCAL_STATE_ROOT", CODE_ROOT / ".finsight"))
    artifacts = None
    if settings.get("bundle_path") or settings.get("report_path"):
        artifacts, _ = load_session_materials(settings)
    research_profile = None
    if (os.environ.get("FINSIGHT_RESEARCH_SESSION_ENABLED") == "1"
            or os.environ.get('FINSIGHT_ORGANIZATION_PREPARATION_ENABLED') == '1'):
        from sec_agent.agent_runtime.research_session_runtime import load_research_runtime_profile
        runtime_profile, case = load_research_runtime_profile(os.environ.get("FIN_REPO_ROOT", CODE_ROOT))
        research_profile = {"title": case["title"], "default_question": case["question"], "branch_topics": case["branch_topics"],
            "research_as_of_policy": "task_creation_time", "cost_expectation_cny": runtime_profile["cost_expectation_cny"],
            "notice": "新问题从空底稿研究；复用原始文档/SQL/索引，不载入旧专家答案。创建任务时绑定研究截止日，资料时效按各来源核查。"}
    from sec_agent.research_foundation.task_attachments import TaskAttachmentStore
    attachment_store = TaskAttachmentStore((Path(settings_path).parent if settings_path else state_root) / "attachments")
    service = ReportSessionService(os.environ["FINSIGHT_REPORT_SESSION_API_URL"], artifacts, audit_root=settings.get("audit_root", str(state_root / "calls")),
        research_profile=research_profile if os.environ.get('FINSIGHT_RESEARCH_SESSION_ENABLED') == '1' else None,
        attachment_store=attachment_store,
        attachment_archive_roots=settings.get('attachment_archive_roots', ()))
    # Organization preparation freezes inputs/configuration without granting
    # personal research or native execution. Admission retains its own flags.
    service.organization_research_profile = research_profile
    import httpx
    from .application.market_data import MarketFeed
    from .api.v1.markets import build_market_router
    market_client = httpx.AsyncClient(timeout=8, headers={"User-Agent": "Mozilla/5.0 FinSight/1.0"})

    from .api.v1.research_cycles import ResearchCycles
    import asyncio
    service.research_cycles = ResearchCycles(attachment_store.root.parent / 'project-library')
    service.research_cycles.sdk = service.sdk

    @asynccontextmanager
    async def lifespan(app):
        worker = asyncio.create_task(service.research_cycles.serve())
        try:
            yield
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)
            await market_client.aclose()
            await service.http.aclose()
    app = FastAPI(title="FinSight Research Session", version="0.1.3", lifespan=lifespan)
    service.intake_enabled = bool(os.environ.get('FINSIGHT_BUSINESS_API_URL'))
    service.intake_library_path = settings.get('research_library') or os.environ.get('FINSIGHT_RESEARCH_LIBRARY_PATH')
    service.intake_receipts_root = (Path(settings_path).parent if settings_path else state_root) / 'submission-receipts'
    from .submission_receipts import SubmissionReceipts
    app.add_middleware(SubmissionReceipts, directory=(Path(settings_path).parent if settings_path else state_root) / 'submission-receipts')
    from .authentication import install_conversation_auth
    install_conversation_auth(app)
    from .oidc_login import install_identity_status
    install_identity_status(app)
    from .business_transport import InternalResearchIdentity, build_business_gateway
    if service.intake_enabled:
        app.add_middleware(InternalResearchIdentity, service=service)
        from .private_funding import ProjectReadBridge
        app.add_middleware(ProjectReadBridge, service=service)
    from .private_funding import funding_router
    app.include_router(funding_router(), prefix='/api/v1')
    app.include_router(build_business_gateway(), prefix='/api/v1')
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    app.include_router(build_report_sessions_router(service), prefix="/api/v1")
    from .api.v1.research_feedback import build_research_feedback_router
    app.include_router(build_research_feedback_router(service), prefix='/api/v1')
    from .api.v1.conversations import build_conversations_router
    app.include_router(build_conversations_router(service), prefix="/api/v1")
    app.include_router(build_market_router(MarketFeed(market_client)), prefix="/api/v1")
    from .api.v1.data_library import build_data_library_router
    app.include_router(build_data_library_router(attachment_store.root, settings.get('conversation_fact_mart'),
        settings.get('research_library') or os.environ.get('FINSIGHT_RESEARCH_LIBRARY_PATH')), prefix='/api/v1')
    from .api.v1.projects import build_projects_router
    app.include_router(build_projects_router(attachment_store.root.parent / 'project-library', service), prefix='/api/v1')
    from .api.v1.asset_workspace import build_asset_workspace_router
    app.include_router(build_asset_workspace_router(attachment_store.root.parent / 'project-library',
        attachments_root=attachment_store.root, fact_mart=settings.get('conversation_fact_mart'),
        research_library=settings.get('research_library') or os.environ.get('FINSIGHT_RESEARCH_LIBRARY_PATH')), prefix='/api/v1')
    from .api.v1.project_workpapers import build_project_workpapers_router
    app.include_router(build_project_workpapers_router(attachment_store.root.parent / 'project-library', service), prefix='/api/v1')
    @app.exception_handler(__import__("httpx").HTTPError)
    async def upstream_error(request, exc):
        status = getattr(getattr(exc, "response", None), "status_code", 502)
        return JSONResponse(status_code=409 if status == 409 else 502,
            content={"detail": "运行服务暂不可用或请求结果未确定；请刷新会话确认。不会自动重发付费请求。"})
    dist = Path(frontend_dist_root or FRONTEND_DIST_ROOT)
    if (dist / "assets").is_dir():
        app.mount("/assets", BuildAssets(directory=dist / "assets"), name="session-assets")
    @app.get("/api/health")
    def health():
        return {"service": "finsight-workbench", "mode": "research_session", "status": "ok", "legacy_report_loaded": artifacts is not None}
    @app.get("/", include_in_schema=False)
    def root():
        return RedirectResponse("/workspace/markets")
    @app.get("/workspace/markets", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/workspace", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/workspace/session", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/workspace/assistant", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/workspace/account", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/workspace/assets", response_class=HTMLResponse, include_in_schema=False)
    @app.get("/workspace/projects", response_class=HTMLResponse, include_in_schema=False)
    def session_page():
        return _frontend_index(dist)
    return app


app = create_app()


__all__ = ["app", "create_app"]
