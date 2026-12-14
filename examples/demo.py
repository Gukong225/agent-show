"""Offline demos: python -B -X utf8 -m examples.demo [all|tools|skills|models|data|memory|planner|function]."""
import argparse
import asyncio
import json
import tempfile
from pathlib import Path
from dataclasses import asdict

from app.application import Application
from app.catalog import DataCatalog, MockDataConnector, ROOT
from app.configuration import load_tools
from app.contracts import ModelInput, ModelPrediction, ToolRequest, require
from app.models import CallableModelLibrary
from tools import ClassificationTool, DetectionTool, ToolRegistry
from validators import OutputValidationError


async def tools_demo():
    """查看配置中的工具，并分别调用五类能力。"""
    tools = load_tools()
    catalog = DataCatalog()
    cases = [('classification', ['optical-2024-10'], {'classes': ['water', 'vegetation']}), ('detection', ['optical-2024-10'], {'confidenceThreshold': 0.9}), ('change_detection', ['optical-2024-10', 'optical-2024-04'], {}), ('preprocessing', ['optical-2024-10', 'sar-2024-10'], {'tileSize': 256}), ('time_series', ['optical-2024-04', 'optical-2024-07', 'optical-2024-10'], {})]
    print('工具目录：', json.dumps([{k: t[k] for k in ('id', 'adapter', 'modelVersion')} for t in tools.list()], ensure_ascii=False))
    for operation, ids, parameters in cases:
        datasets = tuple(await catalog.resolve_many(ids))
        request = ToolRequest(operation, datasets, parameters, run_id='example-tools')
        prepared = tools.bindings[operation].prepare(request)
        result = await tools.execute(request)
        print(json.dumps({'tool': operation, 'inputRoles': [r.role for r in prepared.rasters], **result.to_dict()}, ensure_ascii=False))

async def skills_demo():
    """从示例技能 JSON 执行建筑检测流程，状态仅写临时目录。"""
    with tempfile.TemporaryDirectory(prefix='terra-skill-example-') as directory:
        app = Application(data_dir=directory, skills_config=ROOT / 'skills/building_survey.example.json')
        run = await app.agent.submit({'prompt': '使用建筑调查技能检测秋季影像', 'operation': 'detection', 'datasetIds': ['optical-2024-10']})
        await app.idle()
        artifact = app.store.get_artifact(run['artifacts'][-1]['id'])
        print(json.dumps({'skill': run['skill'], 'steps': run['steps'], 'report': run['report'], 'status': run['status'], 'result': artifact['payload'], 'provenance': artifact['provenance']}, ensure_ascii=False, indent=2))

async def models_demo():
    """从示例模型 JSON 加载 examples.models 中的工厂。"""
    with tempfile.TemporaryDirectory(prefix='terra-config-example-') as directory:
        app = Application(data_dir=directory, models_config=ROOT / 'config/models.example.json')
        run = await app.agent.submit({'prompt': '使用配置中的模型库进行分类', 'operation': 'classification', 'datasetIds': ['optical-2024-10']})
        await app.idle()
        print(json.dumps({'status': run['status'], 'summary': run.get('summary'), 'models': [a['provenance'] for a in run['artifacts']]}, ensure_ascii=False, indent=2))

class SurveyConnector(MockDataConnector):
    """可替换为真实数据库查询的离线连接器示例。"""
    id = 'example-survey-connector'

    def __init__(self):
        record = MockDataConnector().datasets[0].to_dict()
        record.update(id='survey-example-001', source='Survey-Demo', uri='mock://survey/scene.tif', title='自定义数据源示例')
        super().__init__([record])

async def data_demo():
    """将默认目录与自定义来源统一注册、检索。"""
    catalog = DataCatalog([MockDataConnector(), SurveyConnector()])
    records = await catalog.search({'source': 'Survey-Demo'})
    print(json.dumps({'connectorIds': [c.id for c in catalog.connectors], 'records': [d.to_dict() for d in records]}, ensure_ascii=False, indent=2))

async def memory_demo():
    """先分类，再通过成功任务记忆沿用同一影像做检测。"""
    with tempfile.TemporaryDirectory(prefix='terra-memory-example-') as directory:
        app = Application(data_dir=directory)
        first = await app.chat.send({'message': '对春季光学影像做地物分类'})
        await app.idle()
        second = await app.chat.send({'message': '沿用上次数据做目标检测', 'sessionId': first['sessionId']})
        await app.idle()
        run = app.store.get_run(second['session']['messages'][-1]['runIds'][0])
        print(json.dumps({'reusedDatasetIds': run['datasetIds'], 'contextBytes': run['contextBytes'], 'contextKeys': list(run['context']), 'memories': second['session']['memories']}, ensure_ascii=False, indent=2))

class ExamplePlanner:
    """演示规划器接口，不调用大模型。"""
    id = 'example-reference-only-planner'

    async def plan(self, context):
        optical = [d for d in context['availableDatasets'] if d['modality'] == 'optical']
        require(optical, '没有光学数据')
        return {'operation': 'classification', 'datasetIds': [optical[0]['id']]}

async def planner_demo():
    """注入自定义规划器，执行仍走 Agent 的统一校验。"""
    with tempfile.TemporaryDirectory(prefix='terra-planner-example-') as directory:
        app = Application(data_dir=directory, planner=ExamplePlanner())
        run = await app.agent.submit({'prompt': '使用自定义规划器对示例影像进行分类'})
        await app.idle()
        print(json.dumps({'planner': run['planner'], 'datasetIds': run['datasetIds'], 'status': run['status'], 'summary': run.get('summary')}, ensure_ascii=False, indent=2))

def predict(inputs: ModelInput) -> ModelPrediction:
    print('标准模型输入：', json.dumps(asdict(inputs), ensure_ascii=False, indent=2))
    return ModelPrediction('自定义 Python 模型函数包装成功（模拟结果）', {'classes': [{'label': 'water', 'fraction': 1.0}]}, synthetic=True)

async def function_demo():
    """绕过配置，直接把一个 Python predict 函数包装成工具。"""
    library = CallableModelLibrary(predict, model_id='my-python-classifier', version='demo-v1', mode='mock')
    tools = ToolRegistry()
    tools.register(ClassificationTool(library), replace=True)
    data = await DataCatalog().resolve_many(['optical-2024-10'])
    result = await tools.execute(ToolRequest('classification', tuple(data), {'bandOrder': ['red', 'green', 'blue'], 'tileSize': 256, 'scale': 0.0001}))
    print('标准工具输出：', json.dumps(result.to_dict(), ensure_ascii=False, indent=2))

async def validators_demo():
    """演示严格结果约束拦截和关闭业务校验。"""
    config = json.loads((ROOT / 'config/validators.json').read_text(encoding='utf-8'))
    config['validators'][0]['constraints']['minConfidence'] = .99
    with tempfile.TemporaryDirectory(prefix='terra-validation-example-') as directory:
        path = Path(directory) / 'validators.json'
        path.write_text(json.dumps(config), encoding='utf-8')
        data = tuple(await DataCatalog().resolve_many(['optical-2024-10']))
        request = ToolRequest('detection', data)
        try:
            await load_tools(validators_path=path).execute(request)
        except OutputValidationError as exc:
            print(json.dumps(exc.to_dict(), ensure_ascii=False))
        config['enabled'] = False
        path.write_text(json.dumps(config), encoding='utf-8')
        result = await load_tools(validators_path=path).execute(request)
        print(json.dumps({'disabled': result.validation}, ensure_ascii=False))
    # An adapter can inspect feedback and correct its output on the next attempt.
    def repair(inputs):
        feedback = inputs.retry_context['previousFailures']
        label = inputs.parameters['targetClasses'][0] if feedback else 'invalid-class'
        payload = {'type': 'FeatureCollection', 'coordinateReferenceSystem': 'EPSG:4326', 'features': [
            {'type': 'Feature', 'properties': {'class': label, 'confidence': .99},
             'geometry': {'type': 'Point', 'coordinates': [121.15, 31.15]}}]}
        return ModelPrediction('反馈修正示例（模拟）', payload, True)
    tools = load_tools()
    tools.register(DetectionTool(CallableModelLibrary(repair, model_id='feedback-demo', version='1', mode='mock')), replace=True)
    result = await tools.execute(request)
    print(json.dumps({'recovered': result.validation}, ensure_ascii=False))


DEMOS = {"tools": tools_demo, "skills": skills_demo, "models": models_demo, "validators": validators_demo,
         "data": data_demo, "memory": memory_demo, "planner": planner_demo,
         "function": function_demo}

async def run(name):
    for key, demo in DEMOS.items():
        if name in ("all", key):
            print(f"\n=== {key} ===")
            await demo()

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("demo", choices=["all", *DEMOS], nargs="?", default="all")
    asyncio.run(run(parser.parse_args().demo))

if __name__ == "__main__":
    main()
