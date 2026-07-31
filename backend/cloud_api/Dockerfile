FROM python:3.12-slim

WORKDIR /app

# WeasyPrint(보고서 PDF 렌더)가 요구하는 텍스트 스택과 한글 폰트.
# 폰트가 없으면 PDF의 모든 한글이 빈 사각형으로 나온다.
RUN apt-get update \
    && apt-get install --no-install-recommends -y \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libharfbuzz0b \
        libffi8 \
        fonts-nanum \
    && fc-cache -f \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY scripts ./scripts

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
