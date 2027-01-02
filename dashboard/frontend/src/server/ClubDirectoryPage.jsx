import BoardStyle from "../components/RatingBoardStyle.jsx";
import Page from "../views/ClubsPage.jsx";

// The static directory and the in-app navigation shell share the same styles.
export default function ClubDirectoryPage() {
  return (
    <>
      <BoardStyle />
      <style href="vega-club-directory" precedence="rating">
        {styles}
      </style>
      <Page />
    </>
  );
}

const styles = `
:root main:has(>.club-directory-toolbar){--pill-segment-h:26px;--pill-pad:12px;--pill-text:12px;padding-top:14px;margin-bottom:8px}
:root main:has(>.club-directory-toolbar)>.matches-view-switch{margin-bottom:10px}
:root .club-directory-toolbar{gap:8px;margin-bottom:8px}
:root .club-directory-toolbar .club-directory-search,:root .club-directory-toolbar .home-settings{height:34px;min-width:0}
:root .club-directory-toolbar .club-directory-search input,:root .club-directory-toolbar .home-settings-segment{font-size:12px;min-width:0}
:root .club-directory-toolbar .home-settings-segment{height:32px;min-height:0;padding:0 10px;gap:6px}
.club-directory-toolbar .home-settings-segment span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.club-directory-toolbar .filter-reset-button{min-height:26px;padding:4px}
.club-board .rb-heading{min-height:46px}
.club-board .rb-table th button{font:inherit;background:none;border:0;cursor:pointer;color:inherit;padding:0;min-height:32px}
.club-board .rb-table th[aria-sort]:not([aria-sort=none]) button,.club-board .rb-table th button:hover{color:var(--blue)}
.club-board .rb-pills{display:flex;gap:4px}
:root:not([data-own-clubs]) .club-board[data-first] .skeleton-table,:root[data-own-clubs] .club-board[data-first] :is(.rb-table,.rb-pager){display:none}

.club-lines{display:grid;gap:16px;padding:14px 0 16px}
.club-lines p{display:flex;align-items:baseline;gap:8px;margin:0 0 6px}
.club-lines b{font-size:var(--text-md);font-weight:600;color:var(--ink-strong)}
.club-lines small{flex:1;min-width:0;font-size:12px;color:var(--muted)}
.club-lines small span{white-space:nowrap}
.club-lines strong{font-size:var(--text-md);font-weight:600;color:var(--ink-strong);white-space:nowrap}
.club-lines p+div{position:relative;height:18px;margin:0 8px;touch-action:pan-y}
.club-lines p+div::before{content:"";position:absolute;inset:8.5px -8px auto;height:1px;background:var(--grid)}
.club-lines i{position:absolute;top:4px;width:2px;height:10px;margin-left:-1px;background:var(--chart-rest)}
.club-lines i[data-read]{top:1px;height:16px;background:var(--ink-strong)}
.club-lines i[data-own]{z-index:1;top:1px;width:16px;height:16px;margin-left:-8px;border-radius:50%;background:var(--club,var(--ink-strong))}
.club-lines footer{display:flex;justify-content:space-between;margin-top:-10px;font-size:11px;color:var(--muted)}
.club-competition{max-width:clamp(95px,10vw,190px);display:block;text-overflow:ellipsis;overflow:hidden}
.club-board .rb-detail .rb-banner{min-height:80px}
.club-board .rb-detail .rb-facts{margin:10px 0}
.club-board .rb-nav{min-height:36px;padding:8px 0;margin-top:0}
.club-board .rb-bio{overflow-wrap:anywhere}
.club-directory-form{margin-top:12px}
.club-recent{display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:4px;padding:8px 0;border-block:1px solid var(--line)}
.club-recent a{display:grid;gap:2px;text-align:center;padding:3px 1px;border-radius:6px;color:inherit}
.club-recent a:hover,.club-recent a:focus-visible{background:var(--tint)}
.club-recent :is(small,span){font-size:11px;color:var(--muted);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.club-recent strong{font-size:14px;font-weight:600;display:flex;align-items:center;justify-content:center;gap:4px}
.club-recent strong .crest{width:15px;height:15px;object-fit:contain;flex:none}
.club-recent [data-result=V] strong{color:var(--mint)}
.club-recent [data-result=D] strong{color:var(--rose)}
.club-expected{width:100%;border-collapse:collapse;font:inherit;color:inherit}
.club-expected :is(td,th){border:0;border-bottom:1px solid var(--line);font-size:12px;font-weight:450;text-align:right;padding:6px 2px;background:none}
.club-expected th:first-child{text-align:left}
.club-expected thead th{color:var(--muted);font-size:11px;padding-top:7px;padding-bottom:2px;border:0}
.club-expected tr>*:not(:first-child){white-space:nowrap}
.club-expected td{width:18%}.club-expected th:nth-child(3){padding-inline:5px}
.club-expected small,.club-expected td:nth-child(3){color:var(--muted)}
@media(max-width:600px){.clubs-kept{min-height:100vh}}
@media(max-width:930px){
 :root .club-directory-toolbar{grid-template-columns:minmax(0,1fr)}
 :root .club-directory-toolbar .filter-rail{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.65fr) auto;gap:6px;padding:0;margin:0;overflow:visible}
 :root .club-directory-toolbar .settings-picker,:root .club-directory-toolbar .home-settings,:root .club-directory-toolbar .home-settings-segment{min-width:0;width:100%;max-width:none}
 :root .club-directory-toolbar .home-settings-segment{justify-content:space-between;gap:3px;padding:0 7px}
 :root .club-directory-toolbar .club-directory-search input{font-size:16px}
 .club-directory-toolbar .club-directory-search input::placeholder{font-size:12px}
 .club-board .rb-panel{scroll-margin-top:66px}
 .club-board .rb-nav{justify-content:flex-end;text-align:right;padding-left:68px}
 .club-board .club-chart-loading{min-height:320px}
 .club-board .club-form-loading{min-height:184px}
 .club-board .skeleton-table{min-height:671px}
}
@media(max-width:600px){
 :root .club-directory-toolbar .home-settings-segment .icon:first-child{display:none}
 .club-board .rb-table .rb-name{max-width:min(210px,calc(100vw - 235px))}
 .club-board .rb-heading .rb-pills button{padding:7px 8px}
 .club-board .rb-detail .rb-banner{min-height:76px}
 .club-board .rb-facts dt{font-size:11px}
 .club-board .rb-facts>div+div{padding-left:7px}
 .club-board .club-expected thead th{font-size:10px}
 .club-board .club-recent{padding:5px 0}
 .club-board .skeleton-table{min-height:675px}
}
@media(max-width:365px){
 .club-board .rb-table .rb-name{max-width:29vw}
 .club-board .rb-table :is(td,th){padding-inline:2px}
}
`;
