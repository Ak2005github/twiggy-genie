"""Shapes shared by the REST API and the MCP tools."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from .models import Diet
from .services.profile import normalise_allergens, normalise_city

Budget = Annotated[int, Field(gt=0, le=100_000, description="Default budget per order, in rupees")]


class ProfileFields(BaseModel):
    diet: Diet = Diet.nonveg
    allergens: list[str] = Field(default=[], max_length=20)

    @field_validator("diet", mode="before")
    @classmethod
    def _diet(cls, v):
        if not isinstance(v, str):
            return v
        key = v.strip().lower().replace("-", "").replace(" ", "")
        return {"vegetarian": "veg", "nonvegetarian": "nonveg", "egg": "eggetarian"}.get(key, key)

    @field_validator("allergens", mode="before")
    @classmethod
    def _none_is_empty(cls, v):
        return [] if v is None else v

    @field_validator("allergens")
    @classmethod
    def _allergens(cls, v):
        return normalise_allergens(v)


class EvalProfile(ProfileFields):
    city: str = "Bengaluru"
    budget: Budget | None = None

    _city = field_validator("city")(normalise_city)


class SignupIn(ProfileFields):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(default="", max_length=80)
    city: str
    address: str = Field(min_length=3, max_length=300)
    default_budget: Budget | None = None

    _city = field_validator("city")(normalise_city)


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


class ProfilePatch(BaseModel):
    """Only the fields that are sent are changed."""

    name: str | None = Field(default=None, max_length=80)
    diet: Diet | None = None
    allergens: list[str] | None = Field(default=None, max_length=20)
    city: str | None = None
    address: str | None = Field(default=None, min_length=3, max_length=300)
    default_budget: Budget | None = None

    @field_validator("allergens")
    @classmethod
    def _allergens(cls, v):
        return None if v is None else normalise_allergens(v)

    @field_validator("city")
    @classmethod
    def _city(cls, v):
        return None if v is None else normalise_city(v)


class ProfileOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str | None
    name: str
    diet: Diet
    allergens: list[str]
    default_budget: int | None
    address: str
    city: str


class TokenOut(BaseModel):
    token: str
