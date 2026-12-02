"""The agent's tools, one module per domain, and the registry that holds them."""

from app.agent.registry import ToolRegistry
from app.agent.tools.business import business_tools, uses_own_database
from app.agent.tools.charts import chart_tools
from app.agent.tools.documents import document_tools
from app.agent.tools.external import external_tools
from app.core.config import Settings
from app.retrieval.library import DocumentLibrary


def build_registry(
    documents: DocumentLibrary | None = None, settings: Settings | None = None
) -> ToolRegistry:
    """Every tool the agent can call. `search_documents` is offered only when there
    is a document library with at least one shelf Luna can see. `fx_rate` is offered
    with the demo database: with external APIs off it answers with the rate stored in
    its orders (decision 0037). With a business database of your own, the business
    tools are `sql_select` alone and there is no stored rate, so no `fx_rate`
    (decision 0045)."""
    own = settings is not None and uses_own_database(settings)
    tools = business_tools(settings) + ([] if own else external_tools()) + chart_tools()
    shelves = documents.shelf_names() if documents is not None else []
    if shelves:
        tools = document_tools(shelves) + tools
    return ToolRegistry(tools)
