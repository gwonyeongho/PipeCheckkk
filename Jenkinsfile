// 저장소 루트 파이프라인. backend/Jenkinsfile 을 흡수했다.
//
// 이 파이프라인은 **배포하지 않는다.** Jenkins 는 컨테이너 안에서 돌고 그
// 워크스페이스는 도커 볼륨 안에 있어 호스트 파일시스템에 존재하지 않는다.
// compose 의 상대 경로 바인드 마운트는 호스트 데몬이 해석하므로 여기서 배포하면
// 엔진 산출물 자리에 빈 디렉터리가 붙고, gitignore 된 .env 도 워크스페이스에는
// 없어 compose 파일 파싱 자체가 실패한다. 배포는 호스트에서 scripts/deploy.sh 로
// 한다.
//
// 대신 Jenkins 는 공개 URL 에 닿을 수 있으므로, 배포본이 develop 보다 뒤처졌는지
// 감시하는 역할을 맡는다. 2026-08-03 에 배포본이 17 커밋 밀린 채로 아무도
// 모르고 있었던 사고가 이 스테이지가 없어서 생겼다.

pipeline {
  agent any

  options {
    disableConcurrentBuilds()
    buildDiscarder(logRotator(daysToKeepStr: '14', numToKeepStr: '30'))
    timestamps()
  }

  environment {
    PUBLIC_ORIGIN = 'https://i15c102.p.ssafy.io'
  }

  stages {
    stage('Checkout') {
      steps {
        checkout scm
      }
    }

    stage('Detect changes') {
      steps {
        script {
          // 비교 기준은 "지금 배포되어 있는 커밋" 이다. Jenkins 내부 상태가 아니라
          // 실제 배포본을 기준으로 잡아야, 배포가 걸러진 회차가 있어도 다음 회차가
          // 밀린 변경까지 같이 검증한다.
          def deployed = sh(
            script: """
              curl -sf --max-time 10 "\$PUBLIC_ORIGIN/api/health" 2>/dev/null \
                | python3 -c "import json,sys; print(json.load(sys.stdin).get('commit',''))" 2>/dev/null \
                || true
            """,
            returnStdout: true,
          ).trim()

          def known = deployed && sh(
            script: "git cat-file -e '${deployed}^{commit}' 2>/dev/null",
            returnStatus: true,
          ) == 0

          if (known) {
            def changed = sh(
              script: "git diff --name-only ${deployed}..HEAD",
              returnStdout: true,
            ).trim()
            env.BACKEND_CHANGED = changed.split('\n').any { it.startsWith('backend/cloud_api/') } ? 'yes' : 'no'
            echo "배포본 ${deployed} 이후 변경된 파일 ${changed ? changed.split('\n').size() : 0} 개"
          } else {
            // 배포본을 못 읽었거나(=배포 안 됨/구버전) 그 커밋을 모른다면 전부 검증한다.
            env.BACKEND_CHANGED = 'yes'
            echo "배포 커밋을 확인할 수 없어(${deployed ?: '응답 없음'}) 전체를 검증한다"
          }
        }
      }
    }

    stage('Backend sanity') {
      when {
        environment name: 'BACKEND_CHANGED', value: 'yes'
      }
      steps {
        dir('backend/cloud_api') {
          sh '''
            set -e
            python3 --version
            python3 -m venv .venv
            . .venv/bin/activate
            pip install --upgrade pip
            pip install -r requirements.txt
            python -m compileall app
            MONGODB_URL='mongodb://localhost:27017' python -c "import app.main; print('backend import ok')"
          '''
        }
      }
    }

    // 프론트엔드 빌드 검증은 이 에이전트에서 못 돌린다 — 이미지에 node/npm 이 없고,
    // compose 로 우회하려 해도 gitignore 된 .env 때문에 파일 파싱이 실패한다.
    // 되살리려면 에이전트 이미지에 node 20 을 넣고 아래 스테이지를 추가하면 된다:
    //     dir('frontend') { sh 'npm ci && npm run lint && npm run build' }
    // 그때까지는 아래 Deploy drift 가 프론트 배포본까지 함께 감시한다.

    stage('Deploy drift') {
      when {
        anyOf {
          branch 'develop'
          expression { (env.GIT_BRANCH ?: '').endsWith('develop') }
        }
      }
      steps {
        sh '''
          set -e
          HEAD_SHORT="$(git rev-parse --short HEAD)"

          field() {
            curl -sf --max-time 10 "$1" 2>/dev/null \
              | python3 -c "import json,sys; print(json.load(sys.stdin).get('commit',''))" 2>/dev/null \
              || true
          }

          WEB="$(field "$PUBLIC_ORIGIN/build-info.json")"
          API="$(field "$PUBLIC_ORIGIN/api/health")"

          echo "develop HEAD : $HEAD_SHORT"
          echo "배포된 프론트 : ${WEB:-확인 불가}"
          echo "배포된 API   : ${API:-확인 불가}"

          drift=0
          [ "$WEB" = "$HEAD_SHORT" ] || { echo "프론트 배포본이 HEAD 와 다릅니다"; drift=1; }
          [ "$API" = "$HEAD_SHORT" ] || { echo "API 배포본이 HEAD 와 다릅니다"; drift=1; }

          if [ "$drift" -ne 0 ]; then
            echo ""
            echo "호스트에서 다음을 실행해 배포를 맞추세요:"
            echo "    cd /home/ubuntu/socket_test/S15P11C102 && git pull && scripts/deploy.sh"
            exit 1
          fi

          echo "배포본이 develop HEAD 와 일치합니다"
        '''
      }
    }
  }

  post {
    always {
      cleanWs()
    }
  }
}
