export default function AnswerBlock({ text }: { text: string }) {
  return <p className="whitespace-pre-wrap text-[15px] leading-relaxed text-ink-800">{text}</p>;
}
