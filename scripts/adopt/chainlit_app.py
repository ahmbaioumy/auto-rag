"""Chainlit trial: real Chainlit page; the loop (model decision -> tool step -> answer) is our own glue; history via Chainlit's SQLite data layer."""
import os, sqlite3, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import chainlit as cl
import common

HIST = str(common.HERE / "work" / "chainlit-history.sqlite")
DDL = """create table if not exists users(id text primary key, identifier text unique, metadata text, createdAt text);
create table if not exists threads(id text primary key, createdAt text, name text, userId text, userIdentifier text, tags text, metadata text);
create table if not exists steps(id text primary key, name text, type text, threadId text, parentId text, streaming integer, waitForAnswer integer, isError integer, metadata text, tags text, input text, output text, createdAt text, command text, start text, end text, generation text, showInput text, language text, indent integer, defaultOpen integer, autoCollapse integer);
create table if not exists elements(id text primary key, threadId text, type text, chainlitKey text, url text, objectKey text, name text, display text, size text, language text, page integer, autoPlay integer, playerConfig text, forId text, mime text, props text);
create table if not exists feedbacks(id text primary key, forId text, threadId text, value integer, comment text);"""
os.makedirs(os.path.dirname(HIST), exist_ok=True)
with sqlite3.connect(HIST) as _db:
    _db.executescript(DDL)
common.init_db()

@cl.data_layer
def data_layer():
    from chainlit.data.sql_alchemy import SQLAlchemyDataLayer
    return SQLAlchemyDataLayer(conninfo="sqlite+aiosqlite:///" + HIST.replace("\\", "/"))

@cl.password_auth_callback
def login(username, password):
    return cl.User(identifier=username) if username == "reviewer" and password == "trial-pass" else None

@cl.step(type="tool")
async def run_tool(name):
    cl.context.current_step.name = name
    text, cols, rows = common.TOOLS[name]()
    return text

@cl.on_message
async def on_message(msg: cl.Message):
    tool = common.scripted_model(msg.content)          # stand-in model decides
    result = await run_tool(tool)                       # visible step on the page
    await cl.Message(content=result).send()             # final answer
