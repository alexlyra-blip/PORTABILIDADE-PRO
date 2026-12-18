from pydantic import BaseModel, Field, model_validator


class MarginProjectionConfig(BaseModel):
    ativo: bool = True
    salario_minimo_atual: float = Field(default=1621.00, gt=0, le=100000)
    salario_minimo_projetado: float = Field(default=1743.00, gt=0, le=100000)
    reajuste_acima_minimo: float = Field(default=5.36, ge=0, le=100)
    percentual_emprestimo: float = Field(default=35, ge=0, le=100)
    percentual_emprestimo_loas: float = Field(default=30, ge=0, le=100)
    percentual_rmc: float = Field(default=5, ge=0, le=100)
    percentual_rcc: float = Field(default=5, ge=0, le=100)

    @model_validator(mode="after")
    def validate_limits(self):
        if self.salario_minimo_projetado < self.salario_minimo_atual:
            raise ValueError("O salário projetado não pode ser inferior ao atual.")
        cards = self.percentual_rmc + self.percentual_rcc
        if max(self.percentual_emprestimo, self.percentual_emprestimo_loas) + cards > 100:
            raise ValueError("A soma das margens não pode ultrapassar 100%.")
        for field, value in self.model_dump().items():
            if field != "ativo" and abs(value - round(value, 2)) > 1e-8:
                raise ValueError("Use até duas casas decimais nos parâmetros.")
        return self
