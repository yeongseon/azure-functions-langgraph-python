# Copyright (c) 2025 LangChain. MIT; see functional_task.LICENSE.
# Verbatim Python fence: langchain-ai/docs@e54c90a1e8f39064161d9ccffe17eda0e5585d40
# src/snippets/code-samples/langgraph-functional-api-overview-task-exec-py.mdx
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.func import entrypoint, task

checkpointer = InMemorySaver()


@task
def slow_computation(input_value: int) -> int:
    return input_value * 2


@entrypoint(checkpointer=checkpointer)
def my_workflow(some_input: int) -> int:
    future = slow_computation(some_input)
    return future.result()
