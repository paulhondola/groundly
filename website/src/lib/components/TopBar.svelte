<script lang="ts">
  import { asset } from "$app/paths";

  type Props = { current: "study" | "research" | "engineering" };

  let { current }: Props = $props();
</script>

<header class="top">
  <div class="in">
    <a
      class="brand"
      href={current === "study" ? "#top" : "index.html"}
      rel={current === "study" ? undefined : "external"}
      aria-label={current === "study" ? "Groundly, top of page" : "Groundly home"}
      ><img src={asset("mark.svg")} alt="" /><span>Groundly</span></a
    >
    <nav aria-label="Site">
      <a href={current === "study" ? "#top" : "index.html"} rel={current === "study" ? undefined : "external"} aria-current={current === "study" ? "page" : undefined}>
        <svg viewBox="0 0 20 20" aria-hidden="true">
              <circle cx="1.6" cy="5" r="0.95" />
              <circle cx="1.6" cy="8.1" r="0.95" />
              <circle cx="1.6" cy="11.2" r="0.95" />
              <circle cx="1.6" cy="14.3" r="0.95" />
              <circle cx="3.95" cy="5.5" r="0.95" />
              <circle cx="3.95" cy="8.6" r="0.95" />
              <circle cx="3.95" cy="11.7" r="0.95" />
              <circle cx="3.95" cy="14.8" r="0.95" />
              <circle cx="6.3" cy="6" r="0.95" />
              <circle cx="6.3" cy="9.1" r="0.95" />
              <circle cx="6.3" cy="12.2" r="0.95" />
              <circle cx="6.3" cy="15.3" r="0.95" />
              <circle cx="8.65" cy="6.5" r="0.95" />
              <circle cx="8.65" cy="9.6" r="0.95" />
              <circle cx="8.65" cy="12.7" r="0.95" />
              <circle cx="8.65" cy="15.8" r="0.95" />
              <circle cx="18.4" cy="5" r="0.95" />
              <circle cx="18.4" cy="8.1" r="0.95" />
              <circle cx="18.4" cy="11.2" r="0.95" />
              <circle cx="18.4" cy="14.3" r="0.95" />
              <circle cx="16.05" cy="5.5" r="0.95" />
              <circle cx="16.05" cy="8.6" r="0.95" />
              <circle cx="16.05" cy="11.7" r="0.95" />
              <circle cx="16.05" cy="14.8" r="0.95" />
              <circle cx="13.7" cy="6" r="0.95" />
              <circle cx="13.7" cy="9.1" r="0.95" />
              <circle cx="13.7" cy="12.2" r="0.95" />
              <circle cx="13.7" cy="15.3" r="0.95" />
              <circle cx="11.35" cy="6.5" r="0.95" />
              <circle cx="11.35" cy="9.6" r="0.95" />
              <circle cx="11.35" cy="12.7" r="0.95" />
              <circle cx="11.35" cy="15.8" r="0.95" /></svg>Study</a
      >
      <a href="research.html" rel="external" aria-current={current === "research" ? "page" : undefined}>
        <svg viewBox="0 0 20 20" aria-hidden="true">
              <circle cx="1.5" cy="4" r="0.95" />
              <circle cx="3.9" cy="4" r="0.95" />
              <circle cx="6.3" cy="4" r="0.95" />
              <circle cx="8.7" cy="4" r="0.95" />
              <circle cx="11.1" cy="4" r="0.95" />
              <circle cx="13.5" cy="4" r="0.95" />
              <circle cx="15.9" cy="4" r="0.95" />
              <circle cx="18.3" cy="4" r="0.95" />
              <circle cx="1.5" cy="8" r="0.95" />
              <circle cx="3.9" cy="8" r="0.95" />
              <circle cx="6.3" cy="8" r="0.95" />
              <circle cx="8.7" cy="8" r="0.95" />
              <circle cx="11.1" cy="8" r="0.95" />
              <circle cx="13.5" cy="8" r="0.95" />
              <circle cx="1.5" cy="12" r="0.95" />
              <circle cx="3.9" cy="12" r="0.95" />
              <circle cx="6.3" cy="12" r="0.95" />
              <circle cx="8.7" cy="12" r="0.95" />
              <circle cx="1.5" cy="16" r="0.95" />
              <circle cx="3.9" cy="16" r="0.95" />
              <circle cx="6.3" cy="16" r="0.95" /></svg>Research</a
      >
      <a href="engineering.html" rel="external" aria-current={current === "engineering" ? "page" : undefined}>
        <svg viewBox="0 0 20 20" aria-hidden="true">
              <circle cx="0.6" cy="6.7" r="0.95" />
              <circle cx="0.6" cy="13.3" r="0.95" />
              <circle cx="2.8" cy="6.7" r="0.95" />
              <circle cx="2.8" cy="13.3" r="0.95" />
              <circle cx="5" cy="6.7" r="0.95" />
              <circle cx="5" cy="13.3" r="0.95" />
              <circle cx="7.2" cy="6.7" r="0.95" />
              <circle cx="7.2" cy="13.3" r="0.95" />
              <circle cx="0.6" cy="8.9" r="0.95" />
              <circle cx="7.2" cy="8.9" r="0.95" />
              <circle cx="0.6" cy="11.1" r="0.95" />
              <circle cx="7.2" cy="11.1" r="0.95" />
              <circle cx="12.8" cy="6.7" r="0.95" />
              <circle cx="12.8" cy="13.3" r="0.95" />
              <circle cx="15" cy="6.7" r="0.95" />
              <circle cx="15" cy="13.3" r="0.95" />
              <circle cx="17.2" cy="6.7" r="0.95" />
              <circle cx="17.2" cy="13.3" r="0.95" />
              <circle cx="19.4" cy="6.7" r="0.95" />
              <circle cx="19.4" cy="13.3" r="0.95" />
              <circle cx="12.8" cy="8.9" r="0.95" />
              <circle cx="19.4" cy="8.9" r="0.95" />
              <circle cx="12.8" cy="11.1" r="0.95" />
              <circle cx="19.4" cy="11.1" r="0.95" />
              <circle cx="10" cy="10" r="0.95" /></svg>Engineering</a
      >
      <a class="install" href="#start">
        <svg viewBox="0 0 20 20" aria-hidden="true">
              <circle cx="10" cy="2" r="0.95" />
              <circle cx="10" cy="4.8" r="0.95" />
              <circle cx="10" cy="7.6" r="0.95" />
              <circle cx="10" cy="10.4" r="0.95" />
              <circle cx="10" cy="13.2" r="0.95" />
              <circle cx="7.4" cy="10.6" r="0.95" />
              <circle cx="12.6" cy="10.6" r="0.95" />
              <circle cx="4.8" cy="8" r="0.95" />
              <circle cx="15.2" cy="8" r="0.95" />
              <circle cx="2.2" cy="17.6" r="0.95" />
              <circle cx="4.8" cy="17.6" r="0.95" />
              <circle cx="7.4" cy="17.6" r="0.95" />
              <circle cx="10" cy="17.6" r="0.95" />
              <circle cx="12.6" cy="17.6" r="0.95" />
              <circle cx="15.2" cy="17.6" r="0.95" />
              <circle cx="17.8" cy="17.6" r="0.95" /></svg>Install</a
      >
      <a class="gh" href="https://github.com/paulhondola/groundly" aria-label="GitHub">
        <svg aria-hidden="true" viewBox="0 0 24 24">
              <path
                d="M10.226 17.284c-2.965-.36-5.054-2.493-5.054-5.256 0-1.123.404-2.336 1.078-3.144-.292-.741-.247-2.314.09-2.965.898-.112 2.111.36 2.83 1.01.853-.269 1.752-.404 2.853-.404 1.1 0 1.999.135 2.807.382.696-.629 1.932-1.1 2.83-.988.315.606.36 2.179.067 2.942.72.854 1.101 2 1.101 3.167 0 2.763-2.089 4.852-5.098 5.234.763.494 1.28 1.572 1.28 2.807v2.336c0 .674.561 1.056 1.235.786 4.066-1.55 7.255-5.615 7.255-10.646C23.5 6.188 18.334 1 11.978 1 5.62 1 .5 6.188.5 12.545c0 4.986 3.167 9.12 7.435 10.669.606.225 1.19-.18 1.19-.786V20.63a2.9 2.9 0 0 1-1.078.224c-1.483 0-2.359-.808-2.987-2.313-.247-.607-.517-.966-1.034-1.033-.27-.023-.359-.135-.359-.27 0-.27.45-.471.898-.471.652 0 1.213.404 1.797 1.235.45.651.921.943 1.483.943.561 0 .92-.202 1.437-.719.382-.381.674-.718.944-.943"
              /></svg></a
      >
    </nav>
  </div>
</header>

<style>
  .top {
    padding-left: max(5vw, 16px, env(safe-area-inset-left, 0px));
    padding-right: max(5vw, 16px, env(safe-area-inset-right, 0px));
    position: sticky;
    top: env(safe-area-inset-top, 0px);
    z-index: 20;
    view-transition-name: top-bar;
    background: var(--color-bg);
    border-bottom: 1px solid var(--color-frame);
  }
  .top .in {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    min-height: 64px;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 8px;
    font-weight: 600;
    font-size: 20px;
    letter-spacing: -0.03em;
    text-decoration: none;
    /* A thumb's size, without moving anything. */
    flex: none;
    padding: 6px;
    margin: -6px;
  }
  .brand img {
    width: 32px;
    height: 32px;
  }
  .brand span {
    font:
      400 19px/1 "Dune Rise",
      var(--font-sans);
    letter-spacing: 0.06em;
    -webkit-text-stroke: 0.3px;
  }
  .top nav {
    display: flex;
    gap: clamp(12px, 2.4vw, 30px);
  }
  .top nav a {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 15px;
    color: var(--color-mute);
    text-decoration: none;
    padding: 12px 0;
    border-bottom: 2px solid transparent;
  }
  .top nav a:hover,
  .top nav a[aria-current] {
    color: var(--color-ink);
  }
  .top nav a[aria-current] {
    border-color: var(--color-ink);
  }
  .top nav svg {
    width: 18px;
    height: 18px;
    fill: currentColor;
    overflow: visible;
    flex: none;
  }
  .top nav .gh {
    flex: none;
    padding-inline: 11px;
    margin-inline: -11px;
  }
  .top nav .gh svg {
    width: 22px;
    height: 22px;
    display: block;
  }
  /* Narrower, the bar has no room for it beside the pages. */
  @media (max-width: 800px) {
    .top nav .install {
      display: none;
    }
  }
  /* With the spacing between letters a reader may set, the name takes this much sooner. */
  @media (max-width: 680px) {
    .brand span {
      display: none;
    }
  }
  @media (max-width: 480px) {
    .top nav a:not(.gh) svg {
      display: none;
    }
  }
  /* At 320 px the page names don't fit otherwise, and some systems draw them wider than others. */
  @media (max-width: 350px) {
    .top nav a {
      font-size: 14px;
    }
  }
  @media (prefers-reduced-motion: no-preference) {
    @keyframes drift {
      40% {
        transform: translate(var(--x), var(--y));
      }
    }
    .top nav a:is(:hover, :focus-visible) circle {
      animation: drift 0.2s;
    }
    .top nav circle:nth-child(3n) {
      --x: -1.6px;
      --y: -1.2px;
    }
    .top nav circle:nth-child(3n + 1) {
      --x: 1.5px;
      --y: -1.4px;
    }
    .top nav circle:nth-child(3n + 2) {
      --x: 0.4px;
      --y: 1.8px;
    }
  }
</style>
