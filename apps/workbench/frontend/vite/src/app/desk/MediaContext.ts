import {createContext} from 'react'
import type {PublicationSheet} from './sheets/publication'
import type {Entry} from './records'
import type {Figure,TableSeed} from './EditorBridge'

type Extra={sheets?:PublicationSheet[];entries:Entry[];select:(r:Entry)=>Promise<void>;inserted:(item:TableSeed|Figure)=>void}
export const ExtraMedia=createContext<Extra|undefined>(undefined)
