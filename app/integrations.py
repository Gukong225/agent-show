"""Install data-bound model tools alongside the selected general model profile."""
from .catalog import ROOT
from .configuration import load_tools, read_config


def install_integrations(registry):
    from tools.document_base import DocumentWorkspace
    from tools.document_list import DocumentListTool
    from tools.document_read import DocumentReadTool
    from tools.document_create import DocumentCreateTool
    from tools.document_edit import DocumentEditTool
    workspace=DocumentWorkspace()
    for tool in (DocumentListTool(workspace),DocumentReadTool(workspace),DocumentCreateTool(workspace),DocumentEditTool(workspace)):
        if tool.operation not in registry.bindings:registry.register(tool)
    _, config = read_config(ROOT / "config/integrations.json")
    for entry in config["integrations"]:
        if entry["enabled"]:
            tools = load_tools(ROOT / entry["modelsConfig"], ROOT / entry["toolsConfig"],
                               ROOT / entry["validatorsConfig"])
            for dataset_id in entry["datasetIds"]:
                registry.register_route(dataset_id, tools)
    return registry
