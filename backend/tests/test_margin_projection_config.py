import pytest
from pydantic import ValidationError
from app.schemas.margin_projection import MarginProjectionConfig


def test_defaults_match_approved_projection():
    config = MarginProjectionConfig()
    assert config.ativo
    assert config.salario_minimo_atual == 1621
    assert config.salario_minimo_projetado == 1743
    assert config.reajuste_acima_minimo == 5.36
    assert config.percentual_emprestimo == 35
    assert config.percentual_emprestimo_loas == 30
    assert config.percentual_rmc + config.percentual_rcc == 10


def test_configuration_round_trip():
    config = MarginProjectionConfig(ativo=False, salario_minimo_projetado=1800, reajuste_acima_minimo=6.25)
    assert MarginProjectionConfig.model_validate_json(config.model_dump_json()) == config


@pytest.mark.parametrize("params", [
    {"salario_minimo_atual": 0},
    {"salario_minimo_projetado": 1500},
    {"reajuste_acima_minimo": -5},
    {"percentual_rmc": -1},
    {"percentual_emprestimo": 95},
    {"percentual_emprestimo_loas": 95},
    {"reajuste_acima_minimo": 5.361},
    {"percentual_rcc": float("nan")},
])
def test_invalid_config_rejected(params):
    with pytest.raises(ValidationError):
        MarginProjectionConfig(**params)
