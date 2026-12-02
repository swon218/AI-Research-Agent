from typing import Annotated, Literal
from pydantic import BaseModel, Field, StringConstraints

Engine = Literal["adk", "langgraph"]
Mode = Literal["adk", "langgraph", "compare"]
UserText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=6000)]


class ConversationCreate(BaseModel):
    mode: Mode


class QuestionRequest(BaseModel):
    question: UserText
    engine: Engine | None = None


class ClarificationAnswer(BaseModel):
    answer: UserText


class QuestionOption(BaseModel):
    id: str
    text: str


class ClarifyingQuestion(BaseModel):
    question: str
    options: list[QuestionOption] = Field(min_length=2, max_length=4)
    rationale: str


class ClarifyingQuestions(BaseModel):
    questions: list[ClarifyingQuestion] = Field(max_length=3)


class ResearchBrief(BaseModel):
    title: str
    objective: str
    scope: str
    key_questions: list[str]
    constraints: list[str]
    expected_output: str


MAX_SEARCH_CALLS = 4
SEARCH_RESULTS = 5


class SearchQueries(BaseModel):
    queries: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]] = Field(
        min_length=1, max_length=MAX_SEARCH_CALLS
    )
