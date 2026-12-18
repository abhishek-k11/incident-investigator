FROM python:3.13-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY investigator ./investigator
RUN pip install --no-cache-dir .
RUN useradd --create-home app
USER app
ENV HOST=0.0.0.0 PORT=8000
EXPOSE 8000
CMD ["python", "-m", "investigator.web"]
