// 근거 경로를 위에서 아래로 차례로 켭니다. "다시 보기"는 화면에서만 다시 켜고 질문을 다시 실행하지 않습니다.
const STEP = 260

export default function ({ data, parentElement }) {
  const list = parentElement.querySelector("ol")
  const labels = data?.labels ?? []
  const key = JSON.stringify(labels)
  if (list.dataset.key === key) return
  list.dataset.key = key
  list.replaceChildren(
    ...labels.map((label, i) => {
      const item = document.createElement("li")
      item.textContent = label
      item.style.setProperty("--delay", `${i * STEP}ms`)
      return item
    }),
  )
  parentElement.querySelector("button").onclick = () => {
    list.classList.add("off")
    list.offsetWidth // 스타일을 다시 계산하게 해 처음부터 켭니다.
    list.classList.remove("off")
  }
}
