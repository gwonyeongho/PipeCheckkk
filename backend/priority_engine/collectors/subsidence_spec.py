from __future__ import annotations

# 기관코드 두 개가 둘 다 라우팅됩니다 (더미 키로 확인: 1611000 → 500,
# 1613000 → 401. 어느 쪽도 404가 아님). 유효한 키로만 판정되므로 probe.py가
# 둘 다 시도합니다. 한쪽을 지우지 마세요.
BASE_URL = "http://apis.data.go.kr/1611000/undergroundsafetyinfo01"
BASE_URL_FALLBACK = "http://apis.data.go.kr/1613000/undergroundsafetyinfo01"

# ---- 오퍼레이션 (가이드 p.2 「상세기능 목록」 18종 전체)
OPERATIONS = {
    "getImpatEvalutionList01": "지하안전평가 리스트",       # 원문 오타 그대로 (Impat)
    "getImpatEvalutionInfo01": "지하안전평가 정보",
    "getSmallImpactEvalutionList01": "소규모지하안전평가 리스트",
    "getSmallImpactEvalutionInfo01": "소규모지하안전평가 정보",
    "getAfterUndergroundSafetyInspectionList01": "착공후지하안전조사 리스트",
    "getAfterUndergroundSafetyInspectionInfo01": "착공후지하안전조사 정보",
    "getSubsidenceEvalutionList01": "지반침하위험도평가 리스트",
    "getSubsidenceResult01": "지반침하위험도평가 안전조치내용",
    "getSubsidenceExpediency01": "지반침하위험도평가 응급조치내용",
    "getPriorityControlTargetList01": "중점관리대상 리스트",
    "getPriorityControlTargetInfo01": "중점관리대상 정보",
    "getSubsidenceList01": "지반침하사고 리스트",          # ← 우선순위의 정답 데이터
    "getSubsidenceInfo01": "지반침하사고 정보",            # ← 원인·읍면동
    "getProfessionalInstituionList01": "전문기관 리스트",   # 원문 오타 그대로 (Instituion)
    "getProfessionalInstituionInfo01": "전문기관 정보",
    "getProfessionalInstituionresultInfo01": "전문기관 실적",
    "getUndergroundDevelopementProjectList01": "지하개발사업 리스트",  # 원문 오타 (Developement)
    "getUndergroundDevelopementProjectInfo01": "지하개발사업 정보",
}

# 오퍼레이션명에 오타가 3개 있습니다 (Impat, Instituion, Developement).
# 서버가 이 오타 그대로 라우팅하므로 고쳐 쓰면 404가 납니다.
KNOWN_TYPOS = ("Impat", "Instituion", "Developement", "getSmallImpactEvalution")


# ---- (12) 지반침하사고 리스트: getSubsidenceList01 (가이드 p.26-27)
SUBSIDENCE_LIST = "getSubsidenceList01"
SUBSIDENCE_LIST_PARAMS = {
    "sagoDateFrom": "사고기간(시작) YYYYMMDD 필수",
    "sagoDateTo": "사고기간(종료) YYYYMMDD 필수",
    "numOfRows": "페이지당 목록 수",
    "pageNo": "페이지번호",
}
SUBSIDENCE_LIST_FIELDS = {
    "sagoNo": "사고번호",
    "siDo": "시도명: 문자열 '서울특별시'",
    "siGunGu": "시군구명: 문자열 '강남구'",
    "sagoDetail": "상세 발생원인: 자유 텍스트",
    "sagoDate": "발생일자 YYYYMMDD (선택 항목)",
    "no": "순번",
}

# ---- (13) 지반침하사고 정보: getSubsidenceInfo01 (가이드 p.29-30)
SUBSIDENCE_INFO = "getSubsidenceInfo01"
SUBSIDENCE_INFO_PARAMS = {
    "sagoNo": "사고번호 필수",
    "numOfRows": "페이지당 목록 수",
    "pageNo": "페이지번호",
}
SUBSIDENCE_INFO_FIELDS = {
    "sagoNo": "사고번호",
    "siDo": "시도명",
    "siGunGu": "시군구명",
    "dong": "읍면동명: 문자열 '역삼동'",   # ← Level 2 조인 키
    "addr": "상세주소 '12-1'",
    "sagoDate": "발생일자",
    "sinkWidth": "발생규모 폭 (m)",
    "sinkExtend": "발생규모 연장 (m)",
    "sinkDepth": "발생규모 깊이 (m)",
    "grdKind": "발생지역 지질종류 (선택)",
    "sagoDetail": "상세 발생원인: 자유 텍스트",
    "deathCnt": "피해 사망자수",
    "injuryCnt": "피해 부상자수",
    "vehicleCnt": "피해 차량대수",
    "trStatus": "복구상태 '완전복구'",
    "trMethod": "복구방법 '되메움'",
    "trFnDate": "복구완료일자",
    "daStDate": "데이터 생성일자",
}

# ---- (10) 중점관리대상 리스트: getPriorityControlTargetList01 (가이드 p.21)
PRIORITY_TARGET_LIST = "getPriorityControlTargetList01"
PRIORITY_TARGET_LIST_PARAMS = {
    # 대소문자가 비대칭입니다: From은 대문자 F, to는 소문자 t. 원문 그대로입니다.
    "heavyYmdFrom": "지정기간(시작) YYYYMMDD 필수",
    "heavyYmdto": "지정기간(종료) YYYYMMDD 필수",
    "numOfRows": "페이지당 목록 수",
    "pageNo": "페이지번호",
}
PRIORITY_TARGET_LIST_FIELDS = {
    "faciINo": "시설물번호 'WSP2222-000001'",   # [!] faci + 대문자 I + No
    "faciNm": "시설물명",
    "heavyYmd": "중점관리대상 지정일",
    "heavyReason": "중점관리대상 사유",
    "mngNotifyYmd": "관리통보일",
    "no": "순번",
}

# 하수관 원인 필터. `sagoDetail`이 자유 텍스트 VARCHAR(2000)이라 문자열 매칭이
# 유일한 방법입니다. 상수도(급수)와 하수도(배수)를 반드시 구분하세요 -
# "상수도 파열"(가이드 예시)을 하수관으로 세면 우선순위가 오염됩니다.
SEWER_CAUSE_KEYWORDS = ("하수관", "하수도", "오수관", "우수관", "합류관", "배수관")
WATER_CAUSE_KEYWORDS = ("상수관", "상수도", "급수관", "송수관", "배수지")

# 관리청이 확인하기 전 자료는 원인이 "확인중"으로 들어옵니다 (가이드 p.27 각주).
# 결측(None)과 구분해야 합니다. 확인중은 "하수관이 아니다"가 아니라 "모른다"입니다.
UNCONFIRMED_MARKERS = ("확인중", "조사중", "미확인")
