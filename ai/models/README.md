# PipeCheckkk Models

모델은 교체 가능하도록 안정적인 로컬 이름으로 분리합니다.

```text
models/
├── segformer-b2/
│   ├── manifest.json
│   ├── README.md
│   └── weights/          # Hugging Face snapshot, Git 제외
└── qwen2.5-vl-3b-instruct-awq/
    ├── manifest.json
    ├── README.md
    └── weights/          # Hugging Face snapshot, Git 제외
```

애플리케이션은 Hugging Face 저장소 ID가 아니라 `pipecheckkk_ai.model_registry`의 로컬 이름을 사용합니다. 다른 모델을 시험할 때 새 폴더와 registry 항목을 추가하면 기존 제어 계약을 바꾸지 않아도 됩니다.
