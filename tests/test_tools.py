"""The five additional tools outside the web examples also use the synthetic overlay."""

import pytest

from govagent.contracts import ContractToolExecutor, frozen_layer

ACTIONS = {
    "evaluate_school": {"school_keyword": "示例市示例区示例一小学", "year": "2023"},
    "compare_schools": {
        "schools": ["示例市示例区示例一小学", "示例市示例区示例二小学"],
        "year": "2023",
    },
    "school_ranking": {"region_keyword": "示例市", "year": "2023", "target_top_n": 2},
    "region_change": {
        "region_keyword": "示例市",
        "year_a": "2022",
        "year_b": "2023",
        "target_dimension": "基础设施",
    },
    "geographic_ranking": {
        "scope": "province_cities",
        "year": "2023",
        "province": "示例省",
        "top_n": 2,
    },
}


@pytest.mark.parametrize("name", ACTIONS)
def test_other_registered_tools(name):
    wrapper = ContractToolExecutor(frozen_layer().ToolExecutor(), question="示例市示例区")
    response = wrapper.call(name, ACTIONS[name])
    assert response["success"] and wrapper.last_raw["success"]
    assert not wrapper.last_contract.get("metadata_unavailable")
    assert wrapper.ledger.facts


@pytest.mark.parametrize(
    "name,args",
    [
        ("unregistered", {}),
        ("region_change", dict(region_keyword="示例市", year_a="2023", year_b="2022")),
        ("evaluate_region", dict(year="2023", region_keyword="示例市", unexpected=True)),
        (
            "evaluate_region",
            dict(year="2023", region_keyword="示例市", target_dimension="基础设施", topic="网络"),
        ),
        (
            "school_ranking",
            dict(region_keyword="示例市", year="2023", target_rank=1, target_top_n=2),
        ),
        ("draw_chart", dict(title="示例", rows=[])),
    ],
)
def test_rejected_inputs_never_create_evidence(name, args):
    wrapper = ContractToolExecutor(frozen_layer().ToolExecutor(), question="示例市")
    response = wrapper.call(name, args)
    assert not response["success"] and not wrapper.ledger.facts
