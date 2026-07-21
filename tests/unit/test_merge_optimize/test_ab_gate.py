import pytest
from skill_manager.merge_optimize.ab_gate import wilson_lower_bound, ABGate

def test_wilson_lower_bound():
    # 0 wins out of 10 should be 0.0
    assert wilson_lower_bound(0, 10) == 0.0
    
    # 6 wins out of 10 (win_rate 0.6) has a lower bound < 0.5 at 95% confidence
    lb_6_10 = wilson_lower_bound(6, 10, confidence=0.95)
    assert lb_6_10 < 0.5
    
    # 9 wins out of 10 has a lower bound > 0.5
    lb_9_10 = wilson_lower_bound(9, 10, confidence=0.95)
    assert lb_9_10 > 0.5

def test_parse_response_success():
    gate = ABGate()
    json_resp = '''
    ```json
    {
        "rounds": [
            {"round": 1, "winner": "A"},
            {"round": 2, "winner": "B"},
            {"round": 3, "winner": "A"}
        ]
    }
    ```
    '''
    # When not swapped (A=original, B=optimized)
    result = gate._parse_response(json_resp, swapped=False)
    assert result["rounds"] == 3
    assert result["original_wins"] == 2
    assert result["optimized_wins"] == 1
    
    # When swapped (A=optimized, B=original)
    result_swapped = gate._parse_response(json_resp, swapped=True)
    assert result_swapped["rounds"] == 3
    assert result_swapped["optimized_wins"] == 2
    assert result_swapped["original_wins"] == 1

def test_fallback_result():
    gate = ABGate()
    res = gate._fallback_result("network error")
    assert res["win_rate"] == 0.0
    assert res["optimized_wins"] == 0
    assert res["rounds"] == 0
    assert "fail-closed" in res["message"]
