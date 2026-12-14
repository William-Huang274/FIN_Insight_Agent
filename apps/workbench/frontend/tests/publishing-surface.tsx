import React from 'react';
import {createRoot} from 'react-dom/client';
import DocumentEditor from '../vite/src/app/desk/DocumentEditor';
import DeckEditor from '../vite/src/app/desk/DeckEditor';
import {extractDocument, extractDeck} from '../vite/src/app/desk/PublishingContent';
import type {Content, EditorProps, Figure, Selection, TableSeed} from '../vite/src/app/desk/EditorBridge';

type Setup = {
  data: Content; deck?: boolean; title?: string; readOnly?: boolean; tables?: TableSeed[]; figures?: Figure[];
};

const bridge = {
  data: {} as Content,
  selected: null as Selection | null,
  asked: null as Selection | null,
  notifications: [] as string[],
  changes: 0,
  open,
  extract: (deck = false) => deck ? extractDeck(bridge.data) : extractDocument(bridge.data),
};
Object.assign(window, {publishing: bridge});

function Surface({setup}: {setup: Setup}) {
  const [data, setData] = React.useState(setup.data);
  const props: EditorProps = {
    project: 'test', id: 'file', title: setup.title ?? '季度跟踪', data,
    readOnly: setup.readOnly,
    figures: setup.figures ?? [], tables: setup.tables ?? [],
    onSelection: selection => {bridge.selected = selection;},
    onAsk: selection => {bridge.asked = selection;},
    onChange: data => {bridge.data = data; bridge.changes++; setData(data);},
    onNotify: message => {bridge.notifications.push(message);},
    onFigure: () => {throw new Error('Unexpected figure creation');},
  };
  return setup.deck ? <DeckEditor {...props}/> : <DocumentEditor {...props}/>;
}

let version = 0;
const root = createRoot(document.getElementById('root')!);
function open(setup: Setup) {
  Object.assign(bridge, {data: setup.data, selected: null, asked: null, notifications: [], changes: 0});
  root.render(<React.StrictMode><Surface setup={setup} key={++version}/></React.StrictMode>);
}
