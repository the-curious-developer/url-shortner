import illustration from '../images/illustration-working.svg'

export default function Hero({ onGetStarted }) {
  return (
    <section className="hero container">
      <div className="hero-text">
        <h1>More than just shorter links</h1>
        <p>
          Build your brand’s recognition and get detailed insights on how your links are performing.
        </p>
        <button type="button" className="button pill" onClick={onGetStarted}>Get Started</button>
      </div>
      <img className="hero-image" src={illustration} alt="" width="733" height="482" />
    </section>
  )
}
