"""검색 에이전트: 질문에서 엔티티 후보와 로컬 원천 근거를 분리해 반환합니다."""

from __future__ import annotations

import logging
import os
import re
import unicodedata
from datetime import date, datetime
from typing import Any, NamedTuple

from neo4j.exceptions import DriverError, Neo4jError

from members.reasoning.tools.interpret_question import name_candidates
from members.verify import is_law_path
from members.verify.tools.check_claims import APPROVED_LINKS_LABEL
from members.verify.tools.timeline import is_active
from shared.contracts.schemas import (
    Evidence,
    Interpretation,
    RetrievalResult,
    SearchMode,
)
from shared.graph.law import ARTICLES
from shared.llm import LLMUnavailable, embed_texts

from .tools import aura_links
from .tools.chunk_law import build_chunks
from .tools.graph_query import fetch_path_rows
from .tools.hybrid_search import vector_graph_search
from .tools.law_embeddings import CACHE as EMBEDDINGS
from .tools.law_embeddings import StaleEmbeddings, load_vectors
from .tools.law_search import search_law_chunks
from .tools.multi_hop import GraphPathRow, multi_hop_paths
from .tools.resolve_entity import (
    _APPROVED_STATUSES,
    _PARTICLES,
    EntityResolver,
    normalize_name,
    resolve_entity,
)
from .tools.suggest_names import display_name

_SNAPSHOT_DATE = date(2026, 12, 13)
_RESOLVER: EntityResolver | None = None
_DRIVER: Any = None
_LOG = logging.getLogger(__name__)
# 지울 때는 앞뒤 구두점 없이 문구만 봅니다. 원천 값은 구두점을 달리 붙일 수 있습니다.
_APPROVAL_MARK = APPROVED_LINKS_LABEL.removeprefix("; ").removesuffix(": ")
_ID_MARK = re.compile(r"\(ING-\d{6}\)")

_MENTION_BOUNDARY = r"""[\s,.;:!?()\[\]{}<>"'“”‘’|/\\]"""
_NAME_SEPARATORS = r"[\s\-‐‑‒–—―−·ㆍ]*"
_OPENING_MARKS = " \t\r\n\"'“‘(["
_MENTION_ENDING = r"(?:만으로도|으로|에서|은|는|이|가|을|를|의|도|만|과|와|로|에|인)?"
# "없는"을 소리 나는 대로 적은 말입니다("업는", "업슨"). "업체·사업"과 섞이지 않게 낱말의 첫머리만 봅니다.
_MISSPELLED_NONE = r"(?<![가-힣])업(?:는|슨|슴|고|다|써)"
_NEGATED_MENTION = re.compile(
    r"""^[\s"'“”‘’()]*"""
    rf"(?:전혀\s*)?(?:없|{_MISSPELLED_NONE}|아니|아닌|제외|무첨가|미함유|불포함|"
    r"안\s*(?:들어|(?:포함|함유)[하되])|"
    r"(?:들어가|들어\s*있|(?:포함|함유)[하되]|들)지\s*않)"
)
_NEGATED_ACTION_TAIL = re.compile(
    r"^\s*(?:(?:(?:든|들어간|들어\s*있는|포함한|함유한|함유된|함유)\s+)?"
    r"(?:제품|캡슐)(?:은|는|이|가|을|를)?\s*)?"
    r"(?:(?:직구|반입|수입)(?:을|를|이)?(?:하면|해도)?|"
    r"(?:먹|복용|섭취)(?:으면|어도)?)\s*"
    r"(?:안\s*(?:되|돼|됩)|불가능|할\s*수\s*없)"
)
_POSITIVE_MENTION_TAIL = re.compile(
    r"""^[\s"'“”‘’\)\]]*"""
    r"(?:[.!?]*\s*$|"
    r"(?:(?:든|들어간|들어\s*있는|포함한|함유한|함유된|함유)\s+)?"
    r"(?:제품|캡슐)(?:은|는|이|가|을|를|은요|이요)?(?=[\s.!?]|$)|"
    r"(?:있나요|차단되나요|반입되나요)(?=[\s.!?]|$)|"
    r"(?:직구해도\s*(?:되나요|될까요|괜찮나요)|"
    r"반입(?:이\s*)?\s*가능(?:한가요|할까요|해요)|"
    r"먹어도\s*(?:되나요|될까요|괜찮나요))[.!?]*\s*$|"
    r"(?:\d{4}년\s+\d{1,2}월\s+\d{1,2}일\s+기준\s+)?반입차단\s+대상)"
)
# "직구 되나요?", "차단인가요?"처럼 흔히 쓰는 질문 끝말입니다. 뒤집거나 덧붙이는 말이 오면 받지 않도록 문장 끝까지 맞춥니다.
# 질문은 NFKC로 바꿔 비교하므로 "ㄱㄴ"·"ㅠㅠ" 같은 낱자도 같은 꼴로 바꿔 둡니다.
# 이때 "ㅋㅠ"는 "큐"처럼 한 글자로 합쳐지므로 합쳐진 꼴도 넣습니다.
_CHAT_CAN = unicodedata.normalize("NFKC", "ㄱㄴ")
_CHAT_MOOD = "".join(unicodedata.normalize("NFKC", text) for text in ("ㅋ", "ㅎ", "ㅠ", "ㅜ", "ㅋㅠ", "ㅋㅜ", "ㅎㅠ", "ㅎㅜ"))
_MAY = r"(?:되나요?|돼요?|되요|될까요?|됩니까|됨|괜찮나요|괜찮아요|괜찮을까요)"
_TRADE = r"(?:직구|반입|수입|통관|구매|주문)"
_PLAIN_QUESTION_TAIL = re.compile(
    r"""^[\s"'“”‘’\)\]]*(?:(?:혹시|지금도?|아직도?|여전히|이제|요즘|왜|해외에서)\s+)*(?:"""
    rf"(?:{_TRADE}(?:이|은|는)?\s*)?(?:{_MAY}|가능(?:한가요?|할까요?|해요?|합니까|함)?|{_CHAT_CAN})|"
    rf"(?:사도|들여와도|가져와도|{_TRADE}\s*해도)\s*{_MAY}|"
    r"(?:반입\s*)?차단\s*(?:대상|성분)?\s*(?:인가요?|이에요|이예요|입니까)|"
    r"(?:반입\s*)?(?:차단|금지|해제)(?:되나요|돼요|됐나요|됐어요|되었나요)|"
    r"막(?:히나요|혀요|혔나요|혔어요|혀\s*있나요|혀\s*있어요)|풀렸(?:나요|어요)"
    rf")[\s.!?~{_CHAT_MOOD}]*$"
)


# 질문 해석(LLM)이 뽑은 이름은 말투를 가리지 않고 인정하고, 아래의 위험 신호가 하나라도 있을 때만 보류합니다.
# LLM이 긴 이름을 잘라 읽었을 수 있으므로 코드가 질문 원문에서 이름의 앞뒤를 따로 확인합니다.
_NAME_PARTICLE = re.compile(
    r"(?:이라는|이라고|이라서|이라면|이란|이라|라는|라고|이에요|이예요|예요|입니다|인데|이랑|랑|하고|이나|나|이든|이면|"
    r"만으로|으로|에서|한테|까지|부터|조차|마저|은|는|이|가|을|를|의|도|만|과|와|로|에|인)?(?:은|는|도|만|요)?"
    r"(?=$|[^0-9a-z가-힣_\-‐‑‒–—―−·ㆍ])"
)
_ENGLISH_FILLER = (
    r"(?:is|are|was|the|a|an|can|could|i|we|you|do|does|buy|import|bring|order|about|for|of|with|contains?|containing|"
    r"allowed|banned|blocked|legal|illegal|ok|okay|possible|in|into|to|from|and|please|pls|now|still|today)"
)
_DOSE = r"\d+(?:\.\d+)?\s*(?:mg|mcg|μg|g|iu|%|밀리|그램|정|알|캡슐|개|년|월|일)"
# 이름 뒤 첫 낱말이 염·유도체·추출물이나 다른 부위를 가리키면 목록의 그 성분이 아닐 수 있습니다.
_OTHER_SUBSTANCE_NEXT = re.compile(
    r"^[^0-9a-z가-힣]*(?:"
    r"[가-힣]*(?:염|산염|수화물|무수물|화물|이드|아이드|이트|에이트|에스테르|에테르|배당체|유도체|유사체|이성질체|대사체|전구체|"
    r"결정체|복합체|중합체|착물|추출물|추출액|농축액|농축물|분말|오일|알코올|알콜|아민|라제|신)"
    r"(?:이|가|은|는|을|를|의|도|만|이나|나|이랑|랑|과|와|로|으로|인데|이라는|라는|이라고|라고|이래요|래요|이에요|예요|요)?(?=$|[^가-힣])|"
    r"(?:산|염|씨|씨앗|잎|뿌리|껍질|줄기|꽃|열매|오일|계열|유사|비슷|유도|변형|합성|같은|처럼|류|성분\s*(?:과|이랑|하고)\s*비슷)(?=$|[^가-힣]|한|한테|물질|성분)|"
    r"(?:맛|향|이름|상표|브랜드|모양|색)(?=$|[^가-힣]|이|만|의|은|을)|"
    rf"(?!{_ENGLISH_FILLER}(?=$|[^a-z0-9])|{_DOSE})[0-9]*[\-]?[a-z][a-z0-9]*|"
    rf"(?!{_DOSE})\d+)"
)
# 이름 바로 뒤의 포장 수량입니다("3통", "2병씩", "500ml 2병"). "0ml"은 수량이 아니고, "3통합"처럼 이어지는 낱말은 `_clearly_named`가 거릅니다.
_PACKAGE_QUANTITY = re.compile(
    rf"""(?:\s*["'”’)\]]+)?{_NAME_PARTICLE.pattern}"""
    r"(?:[^0-9a-z가-힣]*(?!0+(?:\.0+)?(?![\d.]))\d+(?:\.\d+)?\s*"
    r"(?:통|병|박스|상자|팩|봉지?|포|세트|묶음|캔|스틱|ml|리터|kg|킬로|키로)(?:씩|짜리|정도|쯤)?)+"
)
_RELATED_ONLY = re.compile(r"유도체|유사체|유사\s*(?:물질|성분)|비슷한|닮은|계열|친척|대체\s*(?:물질|성분|품)|사촌|친척뻘|흉내|모방|본떠|본뜬|따라\s*만|변형|개량|바꾼\s*(?:거|건|것|성분|물질|버전)|바꿔\s*만|"
    r"(?:^|\s)같은\s*(?:성분|물질|거|것|종류)")
_NOT_CONTENT = r"(?:문제|상관|탈|이상|필요|근거|규정|조항|이유|효과|부작용|기준|목록|명단|리스트|수|일|적|법|걱정|관계|관련|답|시간|돈|말)"
# "석류씨 이외의"·"석류씨 외에"·"석류씨 외 제품"의 "외"와 "그 밖"입니다. "해외·국내외·예외"처럼 다른 낱말의 끝은 아닙니다.
_GOODS = r"(?:제품|상품|성분|영양제|보충제|식품)"
_OTHERS = rf"(?:다른|딴|나머지|기타|모든|{_GOODS}|것|거|건|게|걸)"
_WORD_START = r"(?:(?<![가-힣])|(?<=성분)|(?<=제품))"
_BESIDES = rf"(?:{_WORD_START}이?외|(?<![가-힣])그\s*밖)(?=의|에|엔|는|로|라면|\s|{_OTHERS})"
_BESIDES_WORD = re.compile(_BESIDES)
# "외에 비타민도"·"외 3종"·"외에 다른 성분이 든"은 그 이름에 더하는 말입니다. "직구해도"·"먹어도"의 "도"는 아닙니다.
_ADDED_NEXT = (
    r"(?:에도|\s*\d+\s*(?:종|가지|개)|(?:의|에)?\s+(?:혹시\s+)?(?:"
    r"(?:[^\s.?!]+\s+)?[0-9a-z가-힣]+(?<![해사와])(?<!먹어)(?<!받아)(?<!들여)도(?![0-9a-z가-힣])|"
    r"(?:[^\s.?!]+\s+){0,2}(?:들어|들었|든(?![가-힣])|함유|포함|섞)))"
)
# 더하는 말이 아니면 그 이름이 아닌 것을 묻는 말입니다: "A 이외의 제품은", "A 외에는", "A 외에 다른 건".
_ANYTHING_BUT = (
    rf"{_BESIDES}(?!{_ADDED_NEXT})(?:의|에는|엔|는|로|라면|에?\s*(?:혹시\s+)?(?:{_OTHERS}|"
    r"뭐|뭔|무엇|무슨|어떤|어느|직구|반입|수입|구매|통관|차단|사도|살))"
)
# "말고·빼고·제외"는 _NOT_CONTAINED가 봅니다. "살 빼면"·"길게 말구"는 이름을 빼는 말이 아닙니다.
_LEFT_OUT = (
    rf"{_WORD_START}(?:(?<!게\s)(?<![하는]지\s)말[곤구]|(?<!살\s)(?<!살을\s)(?<!(?:체중|무게|붓기|지방)\s)(?<!(?:체중을|무게를|붓기를|지방을)\s)빼(?:곤|면|놓)|"
    r"제하고|제한\s+(?:다른|나머지))"
)
# "그 외·그 밖의 성분"은 그 이름에 더하는 말일 수 있어, 제품명과 해제 성분에서만 봅니다(_REST_OF_THAT).
_ASKS_OTHERS = re.compile(rf"{_LEFT_OUT}|(?<!그\s)(?!그){_ANYTHING_BUT}")
# "미국 외 국가"·"관세 외에 드는 비용"처럼 성분·제품이 아닌 것의 나머지입니다.
_OTHER_THINGS = r"(?:나라|국가|지역|곳|데서|사이트|쇼핑몰|매장|시간|목적|용도|방법|경로|비용|요금|배송비|서류|점(?=[은을도이]))"
_OTHER_NOUN = rf"(?:의|에|에는|엔)?\s*(?:(?:다른|딴|필요한|드는|주의할|조심할)\s+)?{_OTHER_THINGS}"
# 앞에 적은 이름을 다시 가리키는 말도 같습니다: "A는 샀는데 이외의 제품은", "A는 됐고요 이거 외에 다른 건", "그 외엔 뭐가", "그거 말곤".
_THAT = rf"(?<![가-힣])(?:그|이|저|요)(?:\s*(?:거|것|건|{_GOODS})|\s+(?!{_OTHER_THINGS})[가-힣]+)\s*"
_CLAUSE_END = r"(?:[.?!,]|(?:[고데면서며요죠까네음함어해]|(?<![직대친])구|(?<![시리비])아|지만|으니|니다|거든)(?:(?![가-힣])|(?=이외)))"
_REST_OF_THAT = re.compile(
    rf"(?:(?<![가-힣])그\s*(?:이\s*)?(?:외|밖)|{_CLAUSE_END}[^0-9a-z가-힣]{{0,9}}(?:이\s*)?외(?=의|에|엔|는|\s|{_OTHERS})|{_THAT}(?:이?(?<![해제예의야])외|밖))(?!{_OTHER_NOUN})|"
    rf"{_THAT}(?:말[곤구]|빼(?:곤|면|놓)|제하고)"
)
# 이름과 "외" 사이에서 말이 끊기면 "외"는 다른 말에 붙은 것입니다: "A를 | 미국 이외의 나라에서", "A 살 때 | 관세 외에", "A는 되나요? | …".
# "A를 넣은 제품 외에"·"A 같은 성분 외에"·"A하고 B 외에"·"A 들어가는 제품 외에"는 끊기지 않은 말입니다.
_PHRASE_END = re.compile(
    r"(?:[을를](?!\s*(?:넣|포함|함유|담|사용|쓴|쓰|원료|주성분|먹|파는))|(?:^|(?<=[제거루료]))는|(?:^|(?<=[품분슐말일약]))은|(?<!정)도|때|"
    r"(?<!하)고|(?<![가돼금])지|[해어아]서|[면며데요게]|(?<!\d)[.?!])[^0-9a-z가-힣]*(?<![0-9a-z가-힣])(?=[0-9a-z가-힣])"
)
# "외"가 붙은 말이 이름이 든 제품이 아니라 "차단 대상"·"되는지"이거나, 나라·비용처럼 성분·제품이 아닌 것의 나머지를 가리키는 자리입니다.
_LISTED_THING = re.compile(r"(?!.*(?:같은|처럼|\s등|해제)).*(?:(?:차단|금지)\s*(?:대상|성분|목록|품목|물질)?|[인는은할될]지)[^0-9a-z가-힣]*$", re.DOTALL)
_OTHER_NOUN_NEXT = re.compile(_OTHER_NOUN)
_ASKED = re.compile(r"(?:나요|까요|가요|니까|[되돼]요)\s*$")
# 반입할 수 있는지를 물은 문장입니다. "직구했는데 먹어도 되나요?"·"임산부에게 금지인가요?"·"직구하면 세금 내나요?"·"어디서 살 수 있나요?"는 아닙니다.
_SAFETY = r"(?:먹|복용|섭취|마시|임산부|임신|수유|아이|부작용|안전|위험)"
_ASKS_IMPORT = re.compile(
    r"^(?!.*(?:어디|어느|어떻게|얼마|언제|며칠|몇))(?:"
    rf".*(?:{_TRADE}\s*[이가은는도을를에]?\s*(?:해도|하는\s*[게건])?|사도|들여와도|가져와도)\s*(?:[되돼될됩]|가능|괜찮|문제\s*없)|"
    rf".*(?:{_TRADE}할|살|들여올|가져올)\s*수\s*있|(?!.*{_SAFETY}).*(?:차단|금지|막히|막혔|해제|허용)"
    rf")(?:(?![는은던한]데|지만|{_SAFETY}|{_OTHER_THINGS}).)*$", re.DOTALL
)
# "그 외에" 다음이 다른 제품·성분이 아니라 "주의할 건"·"궁금한 건"처럼 덧붙이는 말인 자리입니다.
_ASIDE = re.compile(rf"(?!.*(?:{_GOODS}|{_TRADE}(?!\s*(?:할\s*때|하기\s*전|전에))|[되돼될]|가능|[살올]\s*수)).*(?:주의|조심|알아|알려|물어|궁금|확인|준비|참고|필요)", re.DOTALL)
_NAMED_THING = re.compile(rf"(?:^|.*{_GOODS})[^0-9a-z가-힣]*$", re.DOTALL)
_PHRASE_REACH = 60  # 이름 뒤로 이만큼만 봅니다. 아주 긴 질문에서 느려지지 않게 합니다


# "문제없다", "목록에 없다"처럼 들어 있는지가 아닌 "없다"는 부정으로 보지 않습니다.
# "해제로·실제로·문제로·규제로"의 "제로"와, 답하는 방식을 말하는 "길게·어렵게·복잡하게 말고", "살 빼고 싶다"도 같습니다.
_NOT_CONTAINED = re.compile(
    r"안\s*(?:들|든|드러|넣|쓴|썼|포함|함유)|(?:들|들어가|들어\s*있|들어가\s*있|포함되|포함하|함유되|함유하|넣|쓰)(?:지|진|지는|지도)\s*(?:는\s*)?않|"
    r"제거|불검출|미검출|검출\s*(?:안|되지)|(?<![\d.])0(?:\.0+)?\s*(?:mg|mcg|g|%|밀리|퍼센트)|"
    r"무첨가|미함유|불포함|미포함|(?<![가-힣])프리(?![가-힣])|(?<![a-z])free(?![a-z])|(?<![해실문규])제로|"
    r"(?<!지)(?<!지\s)(?<![길렵하]게)(?<![길렵하]게\s)말[고구]|대신|(?<!살)(?<!살\s)(?<!살을\s)빼[고구]|뺀|뺐|뺄|"
    r"(?<!목록에서\s)(?<!대상에서\s)(?<!명단에서\s)(?<!지정에서\s)"
    r"(?<!금지\s성분에서\s)(?<!차단\s성분에서\s)(?<!지정\s성분에서\s)(?:제외|빠진|빠졌)"
)
_ABSENT = re.compile(
    rf"(?P<subject>{_NOT_CONTENT}(?:이|가|은|는|에|에는|에서|엔|도)?\s*(?:(?:이제|이젠|더는|더\s*이상)\s*)?)?(?:없|{_MISSPELLED_NONE})"
)
_ALTERED_BEFORE = re.compile(r"(?:합성|유사|변형|개량|가짜)\s*$")
_OTHER_SUBSTANCE_BEFORE = re.compile(
    r"(?:식물성|천연|볶은|발효|무|비|탈|염산|인산|황산|구연산|질산|초산|주석산|타르타르산|브롬화)\s*$|"
    rf"(?<![a-z0-9])(?!{_ENGLISH_FILLER}\s*$)[0-9]*\-?[a-z][a-z0-9\-]*{_NAME_SEPARATORS}$"
)

# 제품명은 뒤에 판·종류를 나타내는 말이 붙거나, 묻는 것이 그 제품이 아니면 목록의 그 제품이 아닐 수 있습니다.
_OTHER_EDITION = (
    r"(?:플러스|프로|맥스|골드|실버|블랙|화이트|울트라|슈퍼|엑스트라|포르테|스트롱|라이트|미니|프리미엄|디럭스|나이트|데이|키즈|"
    r"에디션|버전|시즌|리뉴얼|개정|신제품|신형|구형|후속|시리즈|라인|세트)"
)
_OTHER_PRODUCT_NEXT = re.compile(rf"^\s*(?:[&+]|{_OTHER_EDITION})|^\s*(?:[가-힣]+\s*)?(?:맛|향)(?=$|[^가-힣]|이|만|의|은|을)")
_OTHER_PRODUCT_AFTER = re.compile(
    r"다른\s*(?:제품|상품|거|것|건|걸|게|영양제|보충제|맛|종류|회사|브랜드|버전)|아니(?:라|고)|아닌|"
    r"짝퉁|가품|가짜|모조|복제|카피|유사품|후속|리뉴얼|케이스|빈\s*(?:병|통|용기|캡슐)|(?:만든|만드는|파는)\s*(?:회사|곳|데|업체|브랜드)|제조사"
)
_OTHER_PRODUCT_BEFORE = re.compile(rf"(?:^|\s)(?:{_OTHER_EDITION}|뉴|네오|신|구|가짜|짝퉁)\s*$|[&+]\s*$")


# 이름 뒤에서 "그것이 아니다"라고 뒤집는 말입니다. "아닌가요?"처럼 되묻는 말은 뺍니다.
_DENIED_AFTER = re.compile(r"아니(?:라|고)|아닌(?!가)")
# 해석이 뽑은 이름은 그 이름이 든 제품을 바로 부정할 때만 막습니다. "제가 먹는 건 아니고"는 이름을 부정한 말이 아닙니다.
_DENIED_PRODUCT = re.compile(
    r"""^[\s"'“”‘’)\]]*(?:(?:든|들어간|들어\s*있는|포함한|함유한|함유된|함유)\s+)?"""
    r"(?:제품|캡슐|상품|영양제|보충제|건|게|거|것)(?:은|는|이|가)?\s*(?:아니라|아니고|아닌(?![가지]))"
)
# 해제 성분은 잘못 확정하면 "차단 대상 아님"이 되므로, "제품" 뒤까지 질문 말로 끝나야 확정합니다.
_PRODUCT_WORD = re.compile(
    r"""^[\s"'“”‘’\)\]]*(?:(?:든|들어간|들어\s*있는|포함한|함유한|함유된|함유)\s+)?"""
    r"(?:(?:제품|캡슐)(?:은|는|이|가|을|를|은요|이요)?)?"
)
_QUESTION_END = re.compile(
    r"\s*(?:(?:있나요|직구해도\s*(?:되나요|될까요|괜찮나요)|먹어도\s*(?:되나요|될까요|괜찮나요)|"
    r"반입(?:이\s*)?\s*가능(?:한가요|할까요|해요)|(?:들여올|가져올|살)\s*수\s*있(?:나요|을까요)|"
    r"(?:\d{4}년\s+\d{1,2}월\s+\d{1,2}일\s+기준\s+)?반입차단\s+대상(?:\s*(?:인가요|이었나요|이에요|맞나요|입니까|에\s*해당(?:하나요|되나요|돼요)))?)"
    r"[.!?\s]*|[.!?\s]*)$"
)


# 해석 없이 규칙만으로 확정할 때 이름 앞에 올 수 있는 자리입니다.
_CLEAR_START = re.compile(
    r"""(?:(?:^|[.!?,])[\s"'“”‘’(\[]*|\d{1,2}\s*[일월](?:\s*(?:기준|시점))?(?:에|로)?\s+)$"""
)
# "어느 법 때문인지가 아니라"처럼 뒤에서 뒤집는 문장은 받지 않도록 끝까지 맞춥니다.
_LAW_QUESTION_TAIL = re.compile(
    r"^\s*어느\s*(?:법령|법|조문)(?:\s*몇\s*조)?\s*때문"
    r"(?:에\s*(?:막혔|차단됐|차단되었)(?:나요|어요|습니까)|인가요|이에요)[.!?\s]*$"
)

# 이름 앞에 띄어 쓴 화학 접두어는 목록에 없는 유도체를 가리킵니다. 모든 접두어를 담은 목록은 아닙니다.
_CHEMICAL_PREFIX = re.compile(
    r"(?:하이드로|하이드록시|메틸|에틸|아세틸|옥소|이소|아이소|데스|노르|알파|베타|감마|시스|트랜스|"
    r"메톡시|에톡시|프로필|부틸|페닐|벤질|벤조일|플루오로|클로로|브로모|니트로|아미노|포밀|카르복시|글루코실|디|트리|테트라|모노)"
    + _NAME_SEPARATORS
    + "$"
)


def _mention_pattern(name: str) -> str:
    spelling = _NAME_SEPARATORS.join(map(re.escape, name))
    return (
        rf"(?:^|(?<={_MENTION_BOUNDARY})){spelling}{_MENTION_ENDING}"
        rf"(?=$|{_MENTION_BOUNDARY})"
    )


def _spelling(key: str) -> str:
    """이름이 적힌 꼴(정규식)입니다. 같은 이름을 붙여 거듭 적으면("멜라토닌멜라토닌") 한 자리로 봅니다("은은" 같은 한 글자 이름은 제외)."""
    once = _NAME_SEPARATORS.join(map(re.escape, key))
    return rf"(?:{once})+" if len(key) > 1 else once


def _said_of_name(pattern: re.Pattern[str], after: str) -> re.Match[str] | None:
    """이름 뒤의 글에서 그 이름에 붙은 pattern을 찾습니다. "석류씨를 미국 이외의 나라에서"처럼 다른 말에 붙은 것은 아닙니다."""
    found, stop = pattern.search(after, 0, _PHRASE_REACH), _PHRASE_END.search(after, 0, _PHRASE_REACH)
    if not found or (stop and stop.end() < found.start()):
        return None
    between, besides = after[: found.start()], _BESIDES_WORD.match(after, found.start())
    if _LISTED_THING.match(between) or _already_asked(between.rstrip(" .?!"), after[found.end():]):
        return None
    if besides and not _NAMED_THING.match(between) and _OTHER_NOUN_NEXT.match(after, besides.end()):
        return None
    return found


def _clearly_named(query: str, start: int, end: int, *, allowed_next: re.Pattern[str] | None = None) -> bool:
    """질문의 그 자리에 적힌 이름이 다른 물질의 일부가 아니고, 없다·뺐다고 한 말도 아닌지 봅니다.

    allowed_next에 맞는 말은 이름 바로 뒤에 와도 다른 물질 이름으로 보지 않습니다.
    """
    before, after = query[:start], re.sub(r"""^\s*["'”’)\]]+""", "", query[end:])
    if before and re.search(r"[0-9a-z가-힣_\-‐‑‒–—―−·ㆍ]$", before):
        return False
    if any(pattern.search(before) for pattern in (_CHEMICAL_PREFIX, _ALTERED_BEFORE, _OTHER_SUBSTANCE_BEFORE)):
        return False
    if not (particle := _NAME_PARTICLE.match(after)):
        return False
    rest = after[particle.end():]
    if _NEGATED_MENTION.match(after) or _NEGATED_MENTION.match(rest) or _DENIED_PRODUCT.match(rest):
        return False
    if _OTHER_SUBSTANCE_NEXT.match(rest) and not (allowed_next and allowed_next.match(rest)):
        return False
    if _RELATED_ONLY.search(rest) or _NOT_CONTAINED.search(rest) or _said_of_name(_ASKS_OTHERS, after):
        return False
    return all(absent["subject"] for absent in _ABSENT.finditer(rest))


def _skip_quantity(query: str, end: int) -> int:
    """이름 뒤에 포장 수량이 있으면 수량이 끝나는 자리를, 없으면 이름이 끝나는 자리를 돌려줍니다.

    "○○ 3통 염산염"을 "○○ 염산염"과 똑같이 검사하려는 것입니다.
    """
    quantity = _PACKAGE_QUANTITY.match(query, end)
    return quantity.end() if quantity else end


def _ends_as_question(after: str) -> bool:
    """이름 뒤가 "제품" 같은 말을 지나 질문 말로 끝나는지 봅니다."""
    if _PLAIN_QUESTION_TAIL.match(after) or _LAW_QUESTION_TAIL.match(after):
        return True
    rest = after[_PRODUCT_WORD.match(after).end():]
    return bool(_PLAIN_QUESTION_TAIL.match(rest) or _QUESTION_END.match(rest))


def _already_asked(sentence: str, following: str) -> bool:
    """이름을 그 문장에서 이미 물어, 뒤의 "그 외…"가 그 답을 막지 않는지 봅니다. 안전만 물었으면 뒤에서 다른 제품을 묻지 않을 때만 그렇습니다."""
    if not (_ends_as_question(sentence) or _ASKED.search(sentence)):
        return False
    return bool(_ASKS_IMPORT.search(sentence) or _ASIDE.match(following))


def _points_back(after: str) -> bool:
    """"○○은 샀는데 그 외 제품은"처럼 이름을 다시 가리켜 그 나머지를 묻는지 봅니다. ○○을 제 문장에서 물었으면("○○ 되나요? 그 외에…") 아닙니다."""
    asked = _NAME_PARTICLE.match(after)
    own_sentence = re.split(r"[.?!]", after[asked.end() if asked else 0:])[0]
    back = _REST_OF_THAT.search(after)
    return bool(back) and (bool(_REST_OF_THAT.search(own_sentence)) or not _already_asked(own_sentence, after[back.end():]))


def _any_released(ids: set[str], resolver: EntityResolver) -> bool:
    return any(resolver.ingredients[i].get("source_listing_status") == "N" for i in ids)


def _interpreted_ids(
    question: str, names: list[str], resolver: EntityResolver
) -> tuple[set[str], list[str]]:
    """질문 해석이 뽑은 포함 성분명을 대조표의 ID로 바꿉니다. 바꾸지 못한 이름은 따로 돌려줍니다.

    질문에 그 이름이 온전히 적혀 있고, 적힌 자리마다 위험 신호(염·유도체, 더 긴 이름, 없다는 말)가 없을 때만 인정합니다.
    모델이 긴 이름을 잘라 읽으면 다른 물질이 확정될 수 있습니다.
    """
    query = unicodedata.normalize("NFKC", question).casefold()
    found: set[str] = set()
    unresolved: list[str] = []
    for name in names:
        ids: set[str] = set()
        for candidate in name_candidates(name):
            key = normalize_name(candidate)
            hits = resolver.ingredient_names.get(key, set()) | resolver.ingredient_aliases.get(key, set())
            spellings = list(re.finditer(_spelling(key), query)) if hits else []
            if key in resolver.leading_only_names and any(query[: at.start()].strip() for at in spellings):
                continue
            # 해제된 성분은 잘못 확정하면 "차단 대상 아님"이 됩니다. 해석만으로는 확정하지 않고 규칙 매칭에 맡깁니다.
            if _any_released(hits, resolver):
                continue
            if spellings and all(
                _clearly_named(query, at.start(), _skip_quantity(query, at.end())) for at in spellings
            ):
                ids = hits
                break
        if ids:
            found.update(ids)
        else:
            unresolved.append(name)
    return found, unresolved


def _interpreted_product(question: str, interpretation: Interpretation, resolver: EntityResolver) -> str | None:
    """질문 해석이 뽑은 제품명을 목록의 제품 ID 하나로 바꿉니다. 말투는 가리지 않고, 조금이라도 다른 제품일 수 있으면 None입니다.

    - 이름이 질문에 그대로 있고 목록의 제품 하나와 같아야 합니다. 성분 이름과도 같으면 무엇을 묻는지 몰라 쓰지 않습니다.
    - 이름을 뺀 나머지에 다른 제품이 또 적혀 있으면 쓰지 않습니다(두 제품 비교, "A 말고 B").
    - 해제된 성분이 연결된 제품은 쓰지 않습니다. 잘못 확정하면 "차단 대상 아님"으로 나갈 수 있어 정해진 끝말로만 확정합니다.
    """
    if interpretation.failed or len(interpretation.products) != 1:
        return None
    key = normalize_name(interpretation.products[0])
    ids = resolver.product_names.get(key, set())
    if len(ids) != 1 or key in resolver.ingredient_names or key in resolver.ingredient_aliases:
        return None
    product_id = next(iter(ids))
    if any(resolver.ingredients[i].get("released_at") for i in resolver.approved(product_id)[0]):
        return None
    # 목록에 있는 더 긴 이름이 질문에 적혀 있으면("Calm"과 "Calm Kids") 해석이 이름을 잘라 읽은 것입니다.
    compact = normalize_name(question)
    if any(key in name and name != key and name in compact for name in resolver.product_names):
        return None
    query = unicodedata.normalize("NFKC", question).casefold()
    spelling = re.compile(_NAME_SEPARATORS.join(map(re.escape, key)))
    found = list(spelling.finditer(query))
    if not found:
        return None
    for at in found:
        end = _skip_quantity(query, at.end())
        before, after = query[: at.start()], re.sub(r"""^\s*["'”’)\]]+""", "", query[end:])
        if not _clearly_named(query, at.start(), end):
            return None
        if _OTHER_PRODUCT_BEFORE.search(before) or _OTHER_PRODUCT_NEXT.search(after) or _OTHER_PRODUCT_AFTER.search(after):
            return None
        if _points_back(after):
            return None
    rest = spelling.sub(" , ", query)
    if any(item["kind"] == "제품" and item["tier"] <= 3 for item in resolve_entity(rest, resolver)):
        return None
    return product_id


def _all_confirmed(name: str, confirmed: set[str], resolver: EntityResolver) -> bool:
    """이름이 가리키는 성분이 있고, 모두 이미 확정한 성분인지 봅니다."""
    ids: set[str] = set()
    for candidate in name_candidates(name):
        key = normalize_name(candidate)
        ids |= resolver.ingredient_names.get(key, set()) | resolver.ingredient_aliases.get(key, set())
    return bool(ids) and ids <= confirmed


def _ingredient_mentions(
    question: str, resolver: EntityResolver
) -> tuple[set[str], set[str], set[str]]:
    """Return positive identities, candidates covered by longer registered names, and negated ones."""
    query = unicodedata.normalize("NFKC", question).casefold()
    compact_query = normalize_name(query)
    observed: dict[tuple[int, int], set[str]] = {}
    positive: set[tuple[int, int]] = set()
    negated: set[str] = set()
    for index in (resolver.ingredient_names, resolver.ingredient_aliases):
        for name, ids in index.items():
            if not name or name not in compact_query:
                continue
            for mention in re.finditer(_mention_pattern(name), query):
                span = mention.span()
                observed.setdefault(span, set()).update(ids)
                before = query[:mention.start()]
                after = query[mention.end():]
                # A preceding Latin word can be part of an unlisted compound.
                if re.match(r"[a-z]", name) and re.search(
                    rf"[a-z][a-z0-9]*{_NAME_SEPARATORS}$", before
                ):
                    continue
                if _CHEMICAL_PREFIX.search(before) or _ALTERED_BEFORE.search(before):
                    continue
                if name in resolver.leading_only_names and before.strip():
                    continue
                if mention.group() in _PARTICLES and before.strip(_OPENING_MARKS):
                    # "슬림컷(Slim Cut)은"의 "은"은 성분 은(Silver)이 아니라 조사일 수 있습니다("은이"·"은도"는 이름입니다). 후보에는 남깁니다.
                    continue
                if _NEGATED_MENTION.match(after):
                    negated.update(ids)
                elif _any_released(ids, resolver) and not _CLEAR_START.search(before):
                    continue  # "뉴 ○○"처럼 앞에 말이 붙으면 다른 물질일 수 있어, 해제 성분은 확정하지 않습니다.
                elif _OTHER_SUBSTANCE_BEFORE.search(before):
                    continue  # "식물성 ○○"·"발효 ○○"는 목록의 그 성분이 아닐 수 있습니다(해석 경로와 같은 검사).
                elif _NOT_CONTAINED.search(after) or _DENIED_AFTER.search(after) or _said_of_name(_ASKS_OTHERS, after):
                    continue  # "○○ 제품 말고"·"○○ 제품이 아니라"는 그 성분에 관한 질문이 아닐 수 있습니다.
                elif _any_released(ids, resolver) and not _ends_as_question(after):
                    continue  # "… 제품 슬림번맥스"처럼 뒤에 다른 말이 있으면 다른 것을 묻는 것일 수 있습니다.
                elif _NEGATED_ACTION_TAIL.match(after):
                    continue  # "직구하면 안 되나요?"는 없다는 말이 아닙니다. 규칙만으로는 확정하지 않고 해석에 맡깁니다.
                elif _POSITIVE_MENTION_TAIL.match(after) or _PLAIN_QUESTION_TAIL.match(after) or (
                    _CLEAR_START.search(before) and _LAW_QUESTION_TAIL.match(after)
                ):
                    positive.add(span)

    matches: set[str] = set()
    covered: set[str] = set()
    remaining: set[str] = set()
    for span, ids in observed.items():
        start, end = span
        if any(left <= start and end <= right and (left, right) != span for left, right in positive):
            covered.update(ids)
        else:
            remaining.update(ids)
            if span in positive:
                matches.update(ids)
    return matches - negated, covered - remaining, negated


def has_multiple_ingredient_mentions(question: str, included: list[str] | None = None) -> bool:
    """Whether search resolution recognizes more than one ingredient in a question."""
    try:
        resolver = _resolver()
    except (OSError, ValueError):
        return False  # 원천 파일이 없으면 안내만 빠집니다(판정에는 쓰지 않습니다)
    positive_ids, covered_ids, negated_ids = _ingredient_mentions(question, resolver)
    interpreted_ids, _ = _interpreted_ids(question, included or [], resolver)
    positive_ids |= interpreted_ids - negated_ids - covered_ids
    ingredient_ids = {
        item["id"]
        for item in resolve_entity(question, resolver)
        if item["kind"] == "성분" and item["id"] not in covered_ids
    }
    ingredient_ids.update(positive_ids)
    return len(ingredient_ids) > 1


def same_name_product_hint(question: str) -> str | None:
    """성분 하나를 적었는데 같은 이름의 제품도 걸렸으면, 다시 물을 국문 성분명을 돌려줍니다. 판정에는 쓰지 않습니다."""
    try:
        resolver = _resolver()
    except (OSError, ValueError):
        return None
    positive_ids, _, _ = _ingredient_mentions(question, resolver)
    if "제품" in question or len(positive_ids) != 1:
        return None
    if not any(item["kind"] == "제품" for item in resolve_entity(question, resolver)):
        return None
    name = resolver.ingredients[next(iter(positive_ids))]["name"].split("*")[0].strip()
    # 국문 이름으로 물었는데도 걸렸다면 같은 안내를 되풀이해도 풀리지 않습니다.
    return None if normalize_name(name) in normalize_name(question) else name


def _as_date(value: Any) -> date | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y%m%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _source_text(value: Any) -> str:
    """원천 값에서 승인 표기와 `(ING-…)` 모양 문자열을 지웁니다.

    Gate 2와 추론이 제품 근거 글에서 승인 연결을 읽으므로, 그 표기는 검색만 붙일 수 있어야 합니다.
    지운 자리에 표기가 다시 만들어질 수 있어 남지 않을 때까지 반복합니다.
    """
    text = str(value)
    while True:
        cleaned = _ID_MARK.sub("", text.replace(_APPROVAL_MARK, ""))
        if cleaned == text:
            return text
        text = cleaned


def _evidence(candidate: dict[str, Any], resolver: EntityResolver) -> Evidence | None:
    """Return evidence from the resolver's source row, without asserting a graph node."""
    entity_id = candidate["id"]
    if candidate["kind"] == "성분":
        row = resolver.ingredients.get(entity_id)
        if row is None:
            return None
        facts = [row["name"]]
        if row.get("name_en"):
            facts.append(row["name_en"])
        facts.append(f"목록 상태 {row.get('source_listing_status') or '미상'}")
        if row.get("designated_at"):
            facts.append(f"지정일 {row['designated_at']}")
        if row.get("released_at"):
            facts.append(f"해제일 {row['released_at']}")
        return Evidence(
            evidence_id=entity_id,
            source="block_ingredient",
            text="; ".join(facts),
            retrieved_at=_SNAPSHOT_DATE,
        )

    row = resolver.products.get(entity_id)
    if row is None:
        return None
    # CONTAINS links are unreviewed, so product evidence must not imply its
    # source ingredient string as a verified product-to-ingredient relation.
    facts = [_source_text(row["name"])]
    if row.get("registered_at"):
        facts.append(f"목록 등록일 {_source_text(row['registered_at'])}")
    return Evidence(
        evidence_id=entity_id,
        source="block_product",
        text="; ".join(facts),
        retrieved_at=_SNAPSHOT_DATE,
        source_updated_at=_as_date(row.get("source_updated_at")),
    )


def _resolver() -> EntityResolver:
    global _RESOLVER
    if _RESOLVER is None:
        resolver = EntityResolver.from_files()
        if "1" in (os.environ.get(aura_links.CHECK_ENV), os.environ.get(aura_links.USE_ENV)):
            _apply_aura_links(resolver)
        _RESOLVER = resolver  # 거르기 전의 연결을 다른 요청이 보지 않게 마지막에 넣습니다
    return _RESOLVER


def _apply_aura_links(resolver: EntityResolver) -> None:
    """Aura의 CONTAINS를 읽기 전용으로 읽습니다.

    PRODUCT_LINKS_AURA_CHECK=1이면 대조 결과를 로그에 남기고, PRODUCT_LINKS_AURA=1이면 CSV 승인 연결 중 Aura에도 있는 것만 검색에 씁니다.
    """
    driver = _graph_driver()
    if driver is None:
        _LOG.warning("NEO4J_URI가 없어 Aura의 CONTAINS를 읽지 못하고 CSV 연결을 씁니다")
        return
    database = os.environ.get("NEO4J_DATABASE") or None
    if os.environ.get(aura_links.CHECK_ENV) == "1":
        aura_links.check_links(driver, resolver.approved_links, database)
    if os.environ.get(aura_links.USE_ENV) == "1":
        resolver.approved_links = aura_links.links_in_aura(driver, resolver.approved_links, database)


def _graph_driver() -> Any:
    """환경 변수 NEO4J_URI가 있으면 드라이버를 돌려줍니다. 없으면 그래프를 조회하지 않습니다.

    .env는 읽지 않습니다. 시험과 CI가 의도하지 않게 공유 DB에 접속하지 않게 하기 위해서입니다.
    """
    global _DRIVER
    uri = os.environ.get("NEO4J_URI")
    if not uri:
        return None
    if _DRIVER is None:
        from neo4j import GraphDatabase

        auth = (os.environ.get("NEO4J_USERNAME", "neo4j"), os.environ.get("NEO4J_PASSWORD", ""))
        _DRIVER = GraphDatabase.driver(uri, auth=auth)
    return _DRIVER


def _as_of(state) -> date:
    """검증·추론과 같이 기준일이 없으면 오늘을 씁니다."""
    value = state.get("as_of")
    return date.fromisoformat(value) if isinstance(value, str) else value or date.today()


def _with_law_basis(rows: list[GraphPathRow]) -> list[GraphPathRow]:
    """조문 버전이 없는 지정이 하나라도 있는 성분은 경로를 모두 뺍니다(R2 보류).

    검증은 조문 근거가 없는 경로를 시행 중으로 보고, 이력 일부만 보내면 기준일 상태가 달라질 수 있습니다.
    경로의 node_ids가 성분과 Rule뿐이면 조문 버전이 없는 것입니다.
    """
    unsupported = {
        row["ingredient_id"]
        for row in rows
        if row.get("has_unversioned_basis")
        or any(len(p["node_ids"]) <= 2 for p in row["paths"])
    }
    if unsupported:
        _LOG.warning(
            "근거 조문 버전이 없는 지정이 있어 경로를 보내지 않습니다: %s",
            sorted(unsupported),
        )
    return [row for row in rows if row["ingredient_id"] not in unsupported]


def _requested_search(state) -> tuple[str | None, bool]:
    """Supervisor가 마지막으로 요청한 (검색 방식, fallback 여부). 결정이 없으면 (None, False)입니다."""
    for decision in reversed(state.get("decisions") or []):
        action = getattr(decision, "action", None)
        if action in ("search", "fallback"):
            return decision.search_mode, action == "fallback"
    return None, False


def _law_search(question: str, requested: str | None) -> tuple[list[Evidence], str | None]:
    """(청크, 실제로 쓴 방식). 임베딩을 쓸 수 없으면 글자 겹침으로 찾고 방식을 적지 않습니다."""
    if requested in ("vector", "hybrid"):
        if (chunks := _index_search(question, requested)) is not None:
            return chunks, requested
        try:
            vectors = load_vectors(ARTICLES, EMBEDDINGS)
            [query_vector] = embed_texts([question])
        except (FileNotFoundError, StaleEmbeddings, LLMUnavailable) as exc:
            _LOG.warning("%s 검색을 할 수 없어 글자 겹침으로 찾습니다: %s", requested, exc)
        else:
            chunks = search_law_chunks(
                question, ARTICLES, mode=requested, query_vector=query_vector, vectors=vectors
            )
            return chunks, requested
    return search_law_chunks(question, ARTICLES), None


class _QueryVector:
    """질문 임베딩을 최대 한 번만 부릅니다(호출 상한에 합산). 실패도 기억해 다시 부르지 않습니다."""

    def __init__(self, question: str) -> None:
        self._question = question
        self._result: list[float] | LLMUnavailable | None = None

    def get(self) -> list[float]:
        """질문 벡터입니다. 임베딩을 쓸 수 없으면 LLMUnavailable입니다."""
        if self._result is None:
            try:
                [self._result] = embed_texts([self._question])
            except LLMUnavailable as exc:
                self._result = exc
            except ValueError as exc:  # 결과 모양이 틀린 임베딩은 쓸 수 없는 것으로 봅니다
                self._result = LLMUnavailable("임베딩 결과를 쓸 수 없습니다")
                self._result.__cause__ = exc
        if isinstance(self._result, LLMUnavailable):
            raise self._result
        return self._result


def _index_hits(query: _QueryVector) -> dict[str, Evidence] | None:
    """Aura 벡터 인덱스가 돌려준 청크 순위(청크 ID -> 그래프의 조문 버전 정보)입니다. 쓸 수 없으면 None입니다.

    그래프에 접속할 수 없으면 질문을 임베딩하지 않습니다. 인덱스가 원천 청크를 모두 돌려주지 않으면 쓰지 않습니다.
    빠진 청크는 그래프의 종료일 없이 결과에 섞일 수 있습니다.
    같은 청크가 조문 버전 둘에 이어진 데이터 오류(ValueError)는 숨기지 않고 올립니다.
    """
    try:
        driver = _graph_driver()
        if driver is None:
            return None
        ids = {chunk.doc_id for chunk in build_chunks(ARTICLES)}
        hits = {
            hit.evidence_id: hit
            for hit in vector_graph_search(
                driver, query.get(), database=os.environ.get("NEO4J_DATABASE") or None, k=len(ids)
            )
        }
    except (FileNotFoundError, LLMUnavailable, DriverError, Neo4jError) as exc:
        # Neo4j 메시지에는 접속 주소가 들어갈 수 있어 종류만 남깁니다.
        _LOG.warning("벡터 인덱스를 쓸 수 없어 로컬 검색으로 찾습니다: %s", type(exc).__name__)
        return None
    if missing := len(ids - set(hits)):
        _LOG.warning("벡터 인덱스에서 청크 %d개가 빠져 로컬 검색으로 찾습니다", missing)
        return None
    return hits


def _index_search(question: str, mode: str) -> list[Evidence] | None:
    """Aura 벡터 인덱스의 순위로 조문 청크를 찾고 그래프의 조문 버전을 붙입니다. 쓸 수 없으면 None입니다."""
    if (hits := _index_hits(_QueryVector(question))) is None:
        return None
    chunks = search_law_chunks(question, ARTICLES, mode=mode, semantic=list(hits))
    return [
        chunk.model_copy(
            update={
                "node_id": hits[chunk.evidence_id].node_id,
                "effective_date": hits[chunk.evidence_id].effective_date,
                "effective_to": hits[chunk.evidence_id].effective_to,
            }
        )
        for chunk in chunks
    ]


# 다른 성분과 이어 적은 자리입니다. 조사와 달리 _NAME_PARTICLE이 받지 않아, 남은 이름을 찾을 때만 더합니다.
_JOINED_NEXT = re.compile(r"[\-‐‑‒–—―−·ㆍ]|처럼|같은|보다")
# 조사("지금은")나 다른 말("비타민 디")에 늘 나오는 이름입니다. 질문 맨 앞이거나 성분을 나열하는 기호가 바로 붙을 때만 셉니다.
_COMMON_SYLLABLES = frozenset({"은", "디"})
_LISTED_NEXT = re.compile(r"[+·ㆍ&/]")


def _stands_alone(name: str, before: str, after: str) -> bool:
    """놓친 이름으로 셀 자리인지 봅니다. 보류할 때만 쓰므로 확정할 때(_clearly_named)보다 넓게 셉니다.

    앞뒤에 붙는 말은 끝이 없어 가리지 않습니다("대마추출물"·"유기농크라톰"). "대마도"처럼 글자만 겹친 말도 보류되지만,
    화면에서 되물으면 됩니다. 놓치면 "차단 대상 아님"이 됩니다.
    """
    if name not in _COMMON_SYLLABLES:
        return True
    if re.search(r"[0-9a-z가-힣_]$", before):
        return False
    if not (_NAME_PARTICLE.match(after) or _JOINED_NEXT.match(after)):
        return False
    return not re.search(r"[0-9a-z가-힣]", before) or bool(_LISTED_NEXT.match(after))


def _unconfirmed_listed_names(
    question: str, confirmed: set[str], resolver: EntityResolver
) -> dict[str, set[str]]:
    """질문에 적혀 있는데 확정하지 않은 목록 이름과 그 성분 ID입니다.

    보류 신호로만 쓰고 확정에는 쓰지 않습니다. 괄호 앞 이름("후박(껍질)"의 "후박")도 보므로 다른 부위일 수 있습니다.
    """
    query, text = (
        unicodedata.normalize("NFKC", question).casefold(),
        normalize_name(question),
    )
    owners: dict[str, set[str]] = {}
    for table in (resolver.ingredient_names, resolver.ingredient_aliases):
        for key, ids in table.items():
            if key and key in text:
                owners.setdefault(key, set()).update(ids)
    for entity_id, row in resolver.ingredients.items():
        if (key := normalize_name(display_name(row["name"]))) and key in text:
            owners.setdefault(key, set()).add(entity_id)
    spans = {
        key: [
            at.span()
            for at in re.finditer(_NAME_SEPARATORS.join(map(re.escape, key)), query)
            if _stands_alone(key, query[: at.start()], query[at.end() :])
        ]
        for key in owners
    }
    every = [span for found in spans.values() for span in found]
    return {
        key: ids
        for key, ids in owners.items()
        if ids - confirmed
        # 더 긴 목록 이름 안에만 있으면 그 이름의 일부입니다.
        and any(
            not any(
                a <= start and end <= b and (a, b) != (start, end) for a, b in every
            )
            for start, end in spans[key]
        )
    }


class _Identified(NamedTuple):
    """질문에서 식별한 후보와, 확정 단계가 쓰는 값입니다."""

    candidates: list[dict[str, Any]]
    positive_ids: set[str]
    doubtful: list[str]
    unique_ingredient: bool
    match_tiers: list[int]


def _identify(question: str, state, resolver: EntityResolver) -> _Identified:
    """대조표·질문 해석으로 제품·성분 후보를 모읍니다. 아직 확정하지 않습니다."""
    positive_ids, covered_ids, negated_ids = _ingredient_mentions(question, resolver)
    raw = state.get("interpretation")
    interpretation = Interpretation.model_validate(raw) if raw is not None else Interpretation()
    interpreted_ids, unresolved = _interpreted_ids(question, interpretation.included, resolver)
    # 글자 매칭이 이미 확정한 성분의 이름은 뒤따르는 말 때문에 위에서 못 바꿨어도 확인 못 한 이름이 아닙니다.
    unresolved = [name for name in unresolved if not _all_confirmed(name, positive_ids, resolver)]
    positive_ids |= interpreted_ids - negated_ids - covered_ids
    product_id = _interpreted_product(question, interpretation, resolver)
    if product_id:
        # 해석이 제품명을 성분 칸에도 적으면, 제품으로 확정한 이름이므로 확인 못 한 성분으로 세지 않습니다.
        unresolved = [name for name in unresolved if normalize_name(name) != normalize_name(interpretation.products[0])]
    # 해석이 불확실·제외로 본 이름과 대조표에서 찾지 못한 이름은 버리지 않고 R1 근거로 넘깁니다.
    doubtful = [*unresolved, *interpretation.unclear, *interpretation.excluded]
    # 해제 성분 옆의 목록에 없는 제품명을 버리면, 그 제품에 대한 질문에 "차단 대상 아님"으로 답하게 됩니다.
    if _any_released(positive_ids, resolver):
        doubtful += [
            name for name in interpretation.products
            if normalize_name(name) not in resolver.product_names
            and not _all_confirmed(name, positive_ids, resolver)
        ]
        # 확정한 성분이 모두 해제 성분이면, 이름 매칭이 놓친 목록 성분("대마", "요힘빈·카페인")도 버리지 않습니다.
        if all(_any_released({i}, resolver) for i in positive_ids):
            doubtful += sorted(
                _unconfirmed_listed_names(question, positive_ids, resolver)
            )
    if interpretation.failed:
        positive_ids, doubtful = set(), [question.strip()]
    candidates = [
        item for item in resolve_entity(question, resolver)
        if item["kind"] != "성분" or item["id"] not in covered_ids
    ]
    if product_id:
        # 짧은 이름의 다른 제품은 이 이름 안에서 걸린 것이라 뺍니다(나머지 글자에 다른 제품이 없음을 위에서 봤습니다).
        named = next(i for i in resolve_entity(resolver.products[product_id]["name"], resolver) if i["id"] == product_id)
        candidates = [{**named, "tier": 3, "confirmed": True}, *(item for item in candidates if item["kind"] != "제품")]
    if not interpretation.products:
        # "5-HTP"처럼 성분과 이름이 같은 제품이 있어도, 해석이 제품으로 보지 않았고 그 제품의 성분도 같으면 성분 질문입니다.
        asked = {normalize_name(name) for name in interpretation.included}
        candidates = [
            item for item in candidates
            if not (
                item["kind"] == "제품"
                and normalize_name(item["name"]) in asked
                and item.get("linked")
                and set(item["linked"]) <= interpreted_ids
            )
        ]
    ingredient_ids = {item["id"] for item in candidates if item["kind"] == "성분"}
    for entity_id in sorted(positive_ids - ingredient_ids):
        candidates.append({"kind": "성분", "id": entity_id, "tier": 3})
    match_tiers = [
        min(item["tier"], 3) if item["id"] in positive_ids else item["tier"]
        for item in candidates
    ]
    return _Identified(
        candidates, positive_ids, doubtful, len(ingredient_ids | positive_ids) == 1, match_tiers
    )


def _split_linked(candidates: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """확정한 제품의 승인 연결 성분을 나눕니다. 제품명 안에 적힌 같은 성분은 따로 확인하지 않습니다.

    (승인 연결이 있는 제품, 그 성분을 뺀 후보)를 돌려줍니다.
    """
    linked_products = [
        item for item in candidates
        if item["kind"] == "제품" and item.get("confirmed") and item.get("approved")
    ]
    approved_ids = {i for item in linked_products for i in item["approved"]}
    rest = [
        item for item in candidates
        if item["kind"] != "성분" or item["id"] not in approved_ids
    ]
    return linked_products, rest


def _confirm(
    question: str,
    identified: _Identified,
    candidates: list[dict[str, Any]],
    linked_products: list[dict[str, Any]],
    resolver: EntityResolver,
) -> tuple[list[str], list[str], dict[str, Evidence]]:
    """후보를 확정해 (엔티티 ID, 확인하지 못한 언급, 근거 노드)를 돌려줍니다."""
    entities: list[str] = []
    unmatched: list[str] = list(identified.doubtful)
    nodes: dict[str, Evidence] = {}

    for candidate in candidates:
        entity_id = str(candidate.get("id") or "")
        is_contract_id = (
            candidate.get("kind") == "제품" and entity_id.startswith("MFDS-PRD-")
        ) or (
            candidate.get("kind") == "성분"
            and entity_id.startswith("ING-")
            and len(entity_id) == len("ING-") + 6
            and entity_id[4:].isdigit()
        )
        confirmed = candidate.get("confirmed")
        if candidate["kind"] == "성분":
            confirmed = (
                identified.unique_ingredient
                and entity_id in identified.positive_ids
                and resolver.ingredients[entity_id]["review_status"] in _APPROVED_STATUSES
            )
        if confirmed and is_contract_id:
            evidence = _evidence(candidate, resolver)
            if evidence is not None:
                entities.append(entity_id)
                nodes[evidence.evidence_id] = evidence
            else:
                unmatched.append(question.strip())
        else:
            unmatched.append(question.strip())

        if candidate in linked_products:
            names = []
            for ingredient_id in candidate["approved"]:
                evidence = _evidence({"kind": "성분", "id": ingredient_id}, resolver)
                entities.append(ingredient_id)
                nodes[ingredient_id] = evidence
                names.append(f"{_source_text(resolver.ingredients[ingredient_id]['name'])}({ingredient_id})")
            product_node = nodes[entity_id]
            nodes[entity_id] = product_node.model_copy(
                update={"text": f"{product_node.text}{APPROVED_LINKS_LABEL}{', '.join(names)}"}
            )
            unmatched.extend(candidate["unapproved"])
        elif candidate.get("kind") == "제품":
            linked = candidate.get("linked", [])
            product = resolver.products.get(entity_id, {})
            raw_ingredients = str(product.get("ingredients_raw") or "").strip()
            if raw_ingredients:
                unmatched.append(raw_ingredients)
            unmatched.extend(candidate.get("unlinked", []))
            if candidate.get("links_reviewed") is not True and not linked and not candidate.get("unlinked"):
                unmatched.append(question.strip())

    if not candidates:
        unmatched.append(question.strip())
    return entities, unmatched, nodes


def _rank_path_chunks(
    retrieval: RetrievalResult, question: str, requested: str | None
) -> tuple[RetrievalResult, SearchMode]:
    """(결과, 실제로 쓴 방식). `hybrid`를 요청받으면 경로에 이어진 청크를 질문과 가까운 순으로 다시 늘어놓습니다.

    순위는 law 경로와 같은 순서로 얻습니다: Aura 벡터 인덱스, 안 되면 로컬 캐시, 둘 다 안 되면 순서를 바꾸지 않고 `graph`.
    질문 임베딩은 한 번만 합니다(호출 상한에 합산됩니다). 인덱스가 조문 버전 중복 같은 데이터 오류(ValueError)를 내면 숨기지 않습니다.
    새 근거는 더하지 않고 순서만 바꿉니다. 경로 밖 조문 청크를 `chunks`에 섞으면 `law_article` 전부를 시행 중인 근거로
    세는 곳(기간 질문의 기준 변경 판정 등)이 달라질 수 있어, 그 결합은 계약을 정한 뒤로 미룹니다.
    성분·제품 질문의 `vector`는 범위 밖이라 `graph`로 적어, 요청과 실제가 다르다는 기록을 남깁니다.
    청크가 없거나 임베딩을 쓸 수 없으면 순서를 바꾸지 않고 `graph`로 적습니다.
    """
    if requested != "hybrid" or not retrieval.chunks:
        return retrieval, "graph"
    query = _QueryVector(question)
    if (hits := _index_hits(query)) is not None:
        source, ranked = "벡터 인덱스", search_law_chunks(
            question, ARTICLES, k=len(hits), mode=requested, semantic=list(hits)
        )
    else:
        try:
            vectors = load_vectors(ARTICLES, EMBEDDINGS)
            source, ranked = "로컬 캐시", search_law_chunks(
                question, ARTICLES, k=len(vectors), mode=requested, query_vector=query.get(), vectors=vectors
            )
        except (FileNotFoundError, StaleEmbeddings, LLMUnavailable, ValueError) as exc:
            _LOG.warning("%s 순위를 쓸 수 없어 경로의 청크 순서를 그대로 둡니다: %s", requested, exc)
            return retrieval, "graph"
    rank = {chunk.evidence_id: i for i, chunk in enumerate(ranked)}
    if not any(chunk.evidence_id in rank for chunk in retrieval.chunks):
        # 경로의 청크가 순위에 하나도 없으면(캐시와 적재 청크의 ID가 어긋남 등) 순서가 바뀐 것이 없다.
        _LOG.warning("%s 순위에 경로의 청크가 없어 graph로 기록합니다.", requested)
        return retrieval, "graph"
    _LOG.info("경로의 청크 순위 원천: %s", source)
    chunks = sorted(retrieval.chunks, key=lambda chunk: rank.get(chunk.evidence_id, len(rank)))
    return retrieval.model_copy(update={"chunks": chunks}), requested


def _with_graph_paths(
    retrieval: RetrievalResult,
    state,
    linked_products: list[dict[str, Any]],
    resolver: EntityResolver,
    question: str = "",
) -> RetrievalResult:
    """확정한 성분의 지정 경로를 Neo4j에서 읽어 붙입니다. NEO4J_URI가 없거나 확정 성분이 없으면 그대로 돌려줍니다."""
    ingredients = [entity for entity in retrieval.entities if entity.startswith("ING-")]
    driver = _graph_driver() if ingredients else None
    if driver is None:
        return retrieval
    rows = fetch_path_rows(driver, ingredients, _as_of(state))
    retrieval = multi_hop_paths(retrieval, _with_law_basis(rows))
    # 제품에서 시작한 질문은 등록일이 있어야 R7(지정 전 등록)을 판정할 수 있습니다.
    if linked_products:
        registered = _as_date(resolver.products[linked_products[0]["id"]].get("registered_at"))
        retrieval = retrieval.model_copy(
            update={
                "paths": [
                    path.model_copy(update={"product_registered_at": registered})
                    for path in retrieval.paths
                ]
            }
        )
    # 요청받은 방식(decisions의 search_mode)이 아니라 실제로 쓴 방식을 적습니다.
    # fallback 여부는 law 경로와 같이 Supervisor의 마지막 검색 결정을 따릅니다.
    requested, fallback = _requested_search(state)
    retrieval, used = _rank_path_chunks(retrieval, question, requested)
    return retrieval.model_copy(update={"search_mode": used, "fallback_used": fallback})


def _without_unlisted_reason(
    retrieval: RetrievalResult, state, linked_products: list[dict[str, Any]], resolver: EntityResolver
) -> RetrievalResult:
    """막힌 이유를 묻는 제품에 지정 중인 성분이 있으면, 이유로 짐작해 적은 목록 밖 이름은 보류 근거에서 뺍니다.

    "A 제품이 카페인 때문에 막혔다던데"에서 진짜 이유가 다른 성분이어도 그 제품이 차단 대상인 것은 같습니다.
    물은 제품마다 연결된 성분이 지정 중이 아니면 그대로 두어, 모르는 이름을 두고 "차단 대상 아님"이라고 답하지 않습니다.
    """
    raw = state.get("interpretation")
    if raw is None or not linked_products or not retrieval.unmatched_mentions:
        return retrieval
    read = Interpretation.model_validate(raw)
    unlisted = {
        name for name in read.included
        if (key := normalize_name(name)) not in resolver.ingredient_names and key not in resolver.ingredient_aliases
    }
    if read.question_type != "basis" or not set(retrieval.unmatched_mentions) <= unlisted:
        return retrieval
    active = {path.edge.ingredient_id for path in retrieval.paths if is_active(path.edge, _as_of(state))}
    if not all(active & set(item["approved"]) for item in linked_products):
        return retrieval
    return retrieval.model_copy(update={"unmatched_mentions": []})


def search_node(state) -> dict[str, RetrievalResult]:
    """Resolve local source candidates into a contract-shaped retrieval result.

    Designation paths and law versions come from Neo4j only when NEO4J_URI is
    set, and only for confirmed (reviewed) ingredients, so PENDING ingredients
    loaded in the graph never reach the evidence. Unconfirmed candidates and
    unreviewed product-ingredient links stay out of entities and evidence nodes;
    the verifier receives them as unmatched.
    """
    question = state.get("question")
    if not isinstance(question, str) or not question.strip():
        raise ValueError("Search Node requires a non-empty question")

    resolver = _resolver()
    identified = _identify(question, state, resolver)
    linked_products, candidates = _split_linked(identified.candidates)
    entities, unmatched, nodes = _confirm(question, identified, candidates, linked_products, resolver)

    retrieval = RetrievalResult(
        entities=list(dict.fromkeys(entities)),
        match_tier=min(identified.match_tiers) if identified.match_tiers else None,
        unmatched_mentions=list(dict.fromkeys(item for item in unmatched if item)),
        chunks=[],
        nodes=list(nodes.values()),
        paths=[],
    )
    # 해석이 성분 이름을 놓치고 law로 분류해도, 대조표에서 성분이 걸리면 일반 조문으로 답하지 않습니다(R2 보류).
    names_ingredient = bool(identified.positive_ids) or any(c["kind"] == "성분" for c in candidates)
    if not names_ingredient and is_law_path({**state, "retrieval": retrieval}):
        # 글자 겹침 검색은 search_mode 계약(graph·vector·hybrid)에 없어 방식을 적지 않습니다.
        requested, fallback = _requested_search(state)
        chunks, used = _law_search(question, requested)
        update = {"chunks": chunks, "search_mode": used, "fallback_used": fallback}
        return {"retrieval": retrieval.model_copy(update=update)}
    retrieval = _with_graph_paths(retrieval, state, linked_products, resolver, question)
    return {"retrieval": _without_unlisted_reason(retrieval, state, linked_products, resolver)}
