 docker rm -f session_manager && docker run -d --name session_manager -p 8000:8000 \
  -v /Users/michael/.docker/run/docker.sock:/var/run/docker.sock \
  -e SQL_HOST=docker.for.mac.host.internal \
  -e COMPUTER_USE_IMAGE=computer_use:latest \
  -e ANTHROPIC_API_KEY="${ANTHROPIC_API_KEY:-}" \
  session_manager:latest && sleep 2 && curl -s -X POST http://localhost:8000/api/sessions/verify-rebuild && echo