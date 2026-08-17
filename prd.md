### background
- in ./computer-use-demo there is a project to demo ai using computer, which offered a dockerfile, and the key logic we should check is streamlit.py
- currently it works fine with one session bind to one docker container,
- streamlit.py offers a chatting dialog for the current session

### tasks
- replace streamlit.py with a FastAPI backend which integrates computer computer_use_demo.loop and computer_use_demo.tools and expose as api's, reuse _lookup_model_conf and related model config in streamlit.py
- this backend will call session_manager micro service in ./session_manager to load/save chatting history
- when load/save chatting history, it will require a uniqe chat session id.
- session_manager micro service in ./session_manager uses postgres as its db to save txt and images in the chat history
- replace the http_server.py in computer_use_demo with this FastAPI backend
- update the related dockerfile to ensure this FastAPI backend and the VNC still working
- implement session_manager micro service with FastAPI to offer load/save chatting history api's by using the db config offer in ./session_manager
