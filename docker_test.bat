@echo off
cd /d "%~dp0"
echo Building and starting the Docker version. Details go to docker_test.log.
(
echo === docker version
docker version
echo === build
docker build -t incident-investigator .
echo === remove old container
docker rm -f incident-investigator
echo === run
docker run -d --name incident-investigator -p 8001:8000 --env-file .env.docker incident-investigator
echo === status
timeout /t 8 >nul
docker ps --filter name=incident-investigator
docker logs incident-investigator
echo === done
) > docker_test.log 2>&1
type docker_test.log
echo.
echo Open http://localhost:8001
pause
