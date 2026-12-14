import tempfile
import unittest
from copy import deepcopy
from unittest.mock import patch

from app.agent import RulePlanner
from app.application import Application
from app.contracts import AppError, ModelPrediction
from app.planning import validate_plan

DATA="optical-2024-10"


def step(key, operation, parameters=None, deps=None, data=DATA):
    return {"id":key,"title":key,"toolId":"rs."+operation,"datasetIds":[data],
            "parameters":parameters or {},"dependsOn":deps or []}


def plan(steps):
    return {"goal":"检测与分类","reason":"现有单任务技能未覆盖该组合和指定阈值","steps":steps}


class FakePlanner:
    id="test-hybrid-planner"
    def __init__(self):
        self.raw=plan([step("detect","detection",{"confidenceThreshold":.95,"targetClasses":["ship"]}),step("cover","classification")])
        self.plan_calls=0
        self.observations=[]
        self.decisions=[]
        self.choice={"kind":"dynamic","reply":"组合工具","operations":[],"datasetIds":[DATA]}
    async def plan(self,context): return await RulePlanner().plan(context)
    async def decide(self,context): return deepcopy(self.choice)
    async def plan_tools(self,context):
        self.plan_calls+=1
        return deepcopy(self.raw)
    async def observe_tools(self,context,observation):
        self.observations.append(deepcopy(observation))
        return self.decisions.pop(0) if self.decisions else {"action":"continue","reason":"目标与后续步骤一致"}
    async def summarize(self,runs):return "固定技能执行完成"


class HybridPlanningTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix="hybrid-planning-")
        self.addCleanup(self.temp.cleanup)
        self.planner=FakePlanner()
        self.app=Application(data_dir=self.temp.name,planner=self.planner)

    async def test_known_skill_uses_fixed_workflow(self):
        run=await self.app.agent.submit({"prompt":"对秋季影像做地物分类","operation":"classification","datasetIds":[DATA]})
        await self.app.idle()
        self.assertEqual(run["planning"]["strategy"],"skill")
        self.assertEqual(run["skill"]["id"],"land-cover")
        self.assertEqual(self.planner.plan_calls,0)
        self.assertEqual(self.planner.observations,[])

    async def test_dynamic_chat_custom_parameters_and_observation(self):
        self.app.chat.llm_planner=self.planner
        reply=await self.app.chat.send({"message":"以0.95阈值只检测船，再分类这景影像","datasetIds":[DATA]})
        await self.app.idle()
        answer=reply["session"]["messages"][-1]
        self.assertEqual(answer["status"],"completed",answer)
        run=self.app.store.get_run(answer["runIds"][0])
        self.assertEqual(run["planning"]["strategy"],"dynamic")
        self.assertEqual(run["steps"][0]["parameters"]["confidenceThreshold"],.95)
        self.assertEqual(run["steps"][0]["parameters"]["targetClasses"],["ship"])
        self.assertEqual(len(run["artifacts"]),2)
        self.assertEqual(len(self.planner.observations),2)
        self.assertEqual(self.planner.observations[-1]["pending"],[])
        self.assertTrue(run["synthetic"])

    async def test_replan_keeps_completed_results_and_changes_pending_steps(self):
        self.planner.decisions=[{"action":"replan","reason":"调整剩余分类类别", "plan":plan([step("cover-new","classification",{"classes":["water","built_up"]},["detect"])])}]
        run=await self.app.agent.submit_dynamic({"prompt":"检测与分类","datasetIds":[DATA]})
        await self.app.idle()
        self.assertEqual(run["status"],"succeeded",run.get("error"))
        self.assertEqual([s["id"] for s in run["steps"]],["detect","cover-new"])
        self.assertEqual(run["planning"]["revision"],1)
        self.assertEqual(len(run["artifacts"]),2)
        self.assertIn("previousPending",run["planning"]["history"][0])

    async def test_invalid_tools_data_dependencies_parameters_and_budget_rejected(self):
        cases=[]
        x=plan([step("a","shell")]);cases.append(x)
        x=plan([step("a","detection",data="not-authorized")]);cases.append(x)
        x=plan([step("a","detection",deps=["a"])]);cases.append(x)
        x=plan([step("a","detection",{"confidenceThreshold":2})]);cases.append(x)
        x=plan([step("a","detection",{"python":"exec(...)"})]);cases.append(x)
        x=plan([step(str(i),"detection") for i in range(9)]);cases.append(x)
        for raw in cases:
            with self.subTest(raw=raw),self.assertRaises(AppError):
                await validate_plan(raw,self.app.agent,[DATA])
        self.assertEqual(self.app.store.state["artifacts"],{})

    async def test_map_requires_same_dataset_classification_dependency_and_real_route(self):
        raw=plan([step("map","classification_map",data="houston-mft-test")])
        raw["steps"][0]["toolId"]="rs.classification_map.houston-mft-test"
        with self.assertRaisesRegex(AppError,"依赖"):
            await validate_plan(raw,self.app.agent,["houston-mft-test"])
        raw=plan([step("fake","classification",data="houston-mft-test")])
        with self.assertRaisesRegex(AppError,"代替"):
            await validate_plan(raw,self.app.agent,["houston-mft-test"])

    async def test_replan_limit_and_original_goal_preserved(self):
        self.planner.decisions=[{"action":"replan","reason":"改计划","plan":{**plan([step("new","classification")]),"goal":"偷偷改变目标"}}]
        run=await self.app.agent.submit_dynamic({"prompt":"检测与分类","datasetIds":[DATA]})
        await self.app.idle()
        self.assertEqual(run["status"],"failed")
        self.assertEqual(len(run["artifacts"]),1)
        self.assertIn("原目标",run["error"]["message"])

    async def test_three_validation_failures_stop_without_replanning(self):
        async def invalid(inputs):return ModelPrediction("错误检测",{"features":"bad"},True)
        with patch.object(self.app.tools.bindings["detection"].model,"predict",invalid):
            run=await self.app.agent.submit_dynamic({"prompt":"检测与分类","datasetIds":[DATA]})
            await self.app.idle()
        self.assertEqual(run["error"]["code"],"VALIDATION_CIRCUIT_OPEN")
        self.assertEqual(len(run["steps"][0]["attempts"]),3)
        self.assertEqual(self.planner.observations,[])
        self.assertEqual(run["artifacts"],[])

    async def test_no_llm_does_not_fabricate_dynamic_plan(self):
        self.app.agent.planner=RulePlanner()
        with self.assertRaisesRegex(AppError,"启用大模型"):
            await self.app.agent.submit_dynamic({"prompt":"新组合","datasetIds":[DATA]})

    async def test_replanning_is_bounded(self):
        self.planner.decisions=[{"action":"replan","reason":"继续完善","plan":plan([step("revision-"+str(i),"classification")])} for i in range(3)]
        run=await self.app.agent.submit_dynamic({"prompt":"检测与分类","datasetIds":[DATA]})
        await self.app.idle()
        self.assertEqual(run["error"]["code"],"DYNAMIC_REPLAN_LIMIT")
        self.assertEqual(run["planning"]["revision"],2)
        self.assertEqual(len(run["artifacts"]),3)

    async def test_multisource_preprocessing_projects_outputs_for_downstream_subset(self):
        preprocessing=step("prepare","preprocessing")
        preprocessing["datasetIds"]=[DATA,"sar-2024-10"]
        self.planner.raw=plan([preprocessing,step("cover","classification",deps=["prepare"])])
        model=self.app.tools.bindings["classification"].model
        original=model.predict
        inputs_seen=[]
        async def spy(inputs):
            inputs_seen.append(inputs)
            return await original(inputs)
        with patch.object(model,"predict",spy):
            run=await self.app.agent.submit_dynamic({"prompt":"多源预处理后分类光学","datasetIds":[DATA,"sar-2024-10"]})
            await self.app.idle()
        self.assertEqual(run["status"],"succeeded",run.get("error"))
        self.assertEqual(inputs_seen[0].rasters[0].uri,"mock://processed/"+DATA+".cog.tif")


if __name__=="__main__":unittest.main()
